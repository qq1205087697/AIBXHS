# -*- coding: utf-8 -*-
r"""
影刀RPA 编码版 Python 模块：Excel 嵌入单元格图片导出

功能：从指定 Excel 文件中，提取指定工作表、指定单元格内的嵌入图片，保存到指定目录。
支持两种嵌入方式：
1. WPS/新版 Excel 的 =DISPIMG() 嵌入单元格图片（cellimages.xml）；
2. 标准浮动图片（drawing 锚点，锚定在目标单元格）。

使用方法（影刀）：
- 在流程中用「调用模块」指令调用本模块；
- 在模块设置中配置输入参数：xlsx_path、sheet_name、cell、out_dir；
- 返回值：saved_files（导出文件路径列表）。

依赖：openpyxl。若影刀 Python 环境未安装，可在影刀中执行：
    pip install openpyxl
（或使用「执行Python脚本」指令：import subprocess; subprocess.run([r'<影刀python路径>\python.exe', '-m', 'pip', 'install', 'openpyxl'])）
"""

import os
import re
import zipfile
from xml.etree import ElementTree

import xbot
from xbot import print as xlog

from . import package
from .package import variables as glv

try:
    from openpyxl.utils import coordinate_to_tuple, get_column_letter
except ImportError:
    coordinate_to_tuple = None
    get_column_letter = None

EXT_MAP = {"png": "png", "jpeg": "jpg", "jpg": "jpg", "gif": "gif", "bmp": "bmp", "webp": "webp"}

NS = {
    "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "etc": "http://www.wps.cn/officeDocument/2017/etCustomData",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
}


# ---------------------------------------------------------------- 内部实现

def _parse_rels(rels_xml):
    """解析 .rels，返回 {rId: Target}。"""
    root = ElementTree.fromstring(rels_xml)
    return {rel.get("Id"): rel.get("Target")
            for rel in root.findall("rel:Relationship", NS)}


def _parse_cellimages(cellimages_xml, rels):
    """解析 cellimages.xml，返回 {图片ID(如 ID_xxx): 包内媒体路径}。"""
    root = ElementTree.fromstring(cellimages_xml)
    mapping = {}
    for ci in root.findall("etc:cellImage", NS):
        cNvPr = ci.find("xdr:pic/xdr:nvPicPr/xdr:cNvPr", NS)
        blip = ci.find("xdr:pic/xdr:blipFill/a:blip", NS)
        if cNvPr is None or blip is None:
            continue
        rid = blip.get(f'{{{NS["r"]}}}embed')
        target = rels.get(rid)
        if target:
            mapping[cNvPr.get("name")] = "xl/" + target.lstrip("/")
    return mapping


def _find_worksheet_path(z, sheet_name):
    """根据 workbook.xml 找到指定工作表对应的包内路径。"""
    wb_xml = ElementTree.fromstring(z.read("xl/workbook.xml"))
    for sheet in wb_xml.findall("m:sheets/m:sheet", NS):
        if sheet.get("name") == sheet_name:
            rid = sheet.get(f'{{{NS["r"]}}}id')
            wb_rels = _parse_rels(z.read("xl/_rels/workbook.xml.rels"))
            target = wb_rels[rid].lstrip("/")
            return target if target.startswith("xl/") else "xl/" + target
    raise ValueError(f"工作表不存在: {sheet_name}")


def _extract_dispimg(z, sheet_path, cell, out_dir, base, sheet_name, saved):
    """处理 WPS DISPIMG 嵌入单元格图片，返回是否找到。"""
    cellimages_path = "xl/cellimages.xml"
    if cellimages_path not in z.namelist():
        return False

    id_rels = _parse_rels(z.read("xl/_rels/cellimages.xml.rels"))
    id_map = _parse_cellimages(z.read(cellimages_path), id_rels)

    sheet_xml = ElementTree.fromstring(z.read(sheet_path))
    row_n, col_n = coordinate_to_tuple(cell.upper())
    c = sheet_xml.find(f"m:sheetData/m:row[@r='{row_n}']/m:c[@r='{cell.upper()}']", NS)
    if c is None:
        return False

    text = "".join(el.text or "" for el in c.iter() if el.text)
    ids = re.findall(r'DISPIMG\("(ID_[A-F0-9]+)"', text)
    if not ids:
        return False

    for idx, img_id in enumerate(ids, start=1):
        full_id = img_id if img_id in id_map else next(
            (k for k in id_map if img_id in k), None)
        if full_id is None:
            raise LookupError(f"cellimages.xml 中未找到图片 ID: {img_id}")
        media = id_map[full_id]
        ext = EXT_MAP.get(os.path.splitext(media)[1].lstrip(".").lower(), "png")
        out_path = os.path.join(out_dir, f"{base}_{sheet_name}_{cell.upper()}.{ext}")
        with open(out_path, "wb") as f:
            f.write(z.read(media))
        saved.append(out_path)
        xlog(f"已导出: {out_path}")
        return True  # 只导出一张
    return True


def _extract_float_images(ws, cell, out_dir, base, sheet_name, saved):
    """处理标准浮动图片（锚定在目标单元格）。"""
    row_n, col_n = coordinate_to_tuple(cell.upper())
    coord = f"{get_column_letter(col_n)}{row_n}"
    matched = []
    for img in ws._images:
        frm = getattr(img.anchor, "_from", None)
        if frm is not None and frm.row + 1 == row_n and frm.col + 1 == col_n:
            matched.append(img)

    for idx, img in enumerate(matched, start=1):
        fmt = img.format if isinstance(img.format, str) else getattr(img.format, "value", "png")
        ext = EXT_MAP.get(str(fmt).lower(), "png")
        out_path = os.path.join(out_dir, f"{base}_{sheet_name}_{coord}.{ext}")
        with open(out_path, "wb") as f:
            f.write(img._data())
        saved.append(out_path)
        xlog(f"已导出: {out_path}")
        break  # 只导出一张
    return bool(matched)


def export_cell_images(xlsx_path, sheet_name, cell, out_dir):
    """提取指定单元格内的嵌入图片并保存到 out_dir，返回导出文件路径列表。"""
    z = zipfile.ZipFile(xlsx_path)
    base = os.path.splitext(os.path.basename(xlsx_path))[0]
    saved = []
    os.makedirs(out_dir, exist_ok=True)

    # 1. WPS DISPIMG 嵌入单元格图片
    sheet_path = _find_worksheet_path(z, sheet_name)
    _extract_dispimg(z, sheet_path, cell, out_dir, base, sheet_name, saved)

    # 2. 标准浮动图片
    from openpyxl import load_workbook
    wb = load_workbook(xlsx_path)
    if sheet_name not in wb.sheetnames:
        raise ValueError(f"工作表不存在: {sheet_name}（可选: {wb.sheetnames}）")
    _extract_float_images(wb[sheet_name], cell, out_dir, base, sheet_name, saved)

    if not saved:
        raise LookupError(f"{sheet_name}!{cell} 中未找到嵌入图片")
    return saved


# ---------------------------------------------------------------- 影刀入口

def main(args):
    """
    影刀「调用模块」入口。

    输入参数（在影刀模块设置的"输入参数"中配置）:
        xlsx_path  str  Excel 文件完整路径
        sheet_name str  工作表页名
        cell       str  单元格坐标，如 AF98
        out_dir    str  图片导出目录（不存在会自动创建）

    输出参数（在影刀模块设置的"输出参数"中配置，类型选"文本"）:
        saved_files  str  导出的图片文件路径（单个字符串）
    """
    # 兼容新版影刀的属性式 args（args.xlsx_path）与旧版字典式 args["xlsx_path"]
    if hasattr(args, "get"):
        xlsx_path = args["xlsx_path"]
        sheet_name = args["sheet_name"]
        cell = args["cell"]
        out_dir = args["out_dir"]
    else:
        xlsx_path = args.xlsx_path
        sheet_name = args.sheet_name
        cell = args.cell
        out_dir = args.out_dir

    xlog(f"开始导出 {xlsx_path} [{sheet_name}]!{cell} 的嵌入图片")
    saved_files = export_cell_images(xlsx_path, sheet_name, cell, out_dir)
    xlog(f"已导出图片: {saved_files}")

    result = saved_files[0]

    # 方式1：直接修改 args（影刀部分版本通过 args 回传输出参数）
    try:
        if hasattr(args, "get"):
            args["saved_files"] = result
        else:
            args.saved_files = result
    except Exception:
        pass

    # return 纯文本路径：「调用模块」指令（返回值类型=字符串）直接得到路径
    return result
