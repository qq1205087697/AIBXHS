import React from "react";
import {
  Alert,
  AutoComplete,
  Button,
  Card,
  ConfigProvider,
  Col,
  DatePicker,
  Descriptions,
  Form,
  Input,
  InputNumber,
  Modal,
  Result,
  Row,
  Select,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
  Upload,
  message,
} from "antd";
import { ArrowLeft, ChevronDown, ChevronRight, CopyPlus, Download, FileSpreadsheet, MinusCircle, Plus, PlusCircle, RefreshCw, Save } from "lucide-react";
import { useNavigate, useSearchParams } from "react-router-dom";
import dayjs, { Dayjs } from "dayjs";
import type { FormInstance } from "antd";
import { developmentBotApi, listingGenerationApi, productSelectionApi, productsApi, type DevelopmentProject, type ProductDevelopmentPayload } from "../api";
import { useAuth } from "../contexts/AuthContext";
import ImagesUpload from "../components/ImagesUpload";
import StoreGroupPicker, { fetchAllStores, skuPrefixFromGroupName } from "../components/StoreGroupPicker";

const { Title, Text } = Typography;

// 商品类目选项（来源：业务「商品类型」清单截图，仅保留英文词组，一个词组一个选项）
const CATEGORY_OPTIONS = [
  "DISHWARE PLATE",
  "COSTUME OUTFIT",
  "DECORATIVE CUTOUT",
  "PARTY FAVOR",
  "HANGING ORNAMENT",
  "DISPOSABLE NAPKIN",
  "BALLOON",
  "BANNER",
  "COSTUME HEADWEAR",
  "CAKE TOPPER",
  "GIFT WRAP",
  "PET APPAREL",
  "FOOD PREPARATION MOLD",
  "Necklace",
  "PARTY SUPPLIES",
  "GREETING CARD",
  "Label",
  "CARD STOCK",
  "ART SUPPLIES",
  "Skewer",
  "Fork",
  "BLANK BOOK",
  "HANDBAG",
  "BACKPACK",
  "TOTE BAG",
  "ANIMAL SHELTER",
  "Small Animal Habitat Décor",
  "TABLE RUNNER",
  "Decorative Ribbon & Trim",
].map((value) => ({ label: value, value }));

const URGENCY_OPTIONS = ["一般", "十分紧急"].map((value) => ({ label: value, value }));

const SEASONALITY_OPTIONS = [
  "日常",
  "夏季",
  "圣诞节",
  "万圣节",
  "狂欢节",
  "跨年",
  "冬季",
  "感恩节",
  "复活节",
  "5月毕业季",
  "斋月",
  "四叶草",
  "独立日",
].map((value) => ({ label: value, value }));

// 颜色下拉选项（业务给定清单与顺序，统一英文标准色名）；同时供产品管理基本信息颜色字段复用
export const COLOR_OPTIONS = [
  "Beige", "Black", "Blue", "Bronze", "Brown", "Clear", "Gold", "Green", "Grey", "Metallic",
  "Multicolor", "Off White", "Orange", "Pink", "Purple", "Red", "Silver", "Turquoise", "White", "Yellow",
];

// 采购链接 + 采购信息按组对应（一组 = 链接框 + 信息框）
interface PurchaseItem {
  link?: string;
  info?: string;
}

// 关联店铺：每行单选一个具体店铺（StoreGroupPicker），多行可添加多个店铺分别填数量；
// 兼容历史草稿：path 中也可能是旧版店铺分组名（面板归入「已选历史项」）
interface StoreRow {
  path?: string;
  quantity?: number;
  /** 店铺行 SKU：按「国家缩写-分组字母-序号」自动生成（如 USA-E-2000），可手动修改 */
  sku?: string;
}

interface ProductBaseRow {
  title: string;
  product_title: string;
  product_name_zh: string;
  category: string;
  store_rows?: StoreRow[];
  purchase_items?: PurchaseItem[];
  purchase_info?: string;
  urgency: string;
  seasonality?: string;
  /** 颜色（主表单选填，变体行必填；可从色板选择或输入自定义颜色） */
  color?: string;
  competitors?: string;
  purchase_price?: number;
  selling_price?: number; // 售价（保存为含价格符号字符串，如 ¥99.00）
  de_keywords?: string;
  en_keywords?: string;
  au_keywords?: string;
  development_date?: Dayjs | null;
  reference_images?: string[];
  warehouse_note?: string;
  // 新品 Listing 内容（AI 自动生成、可修改）
  listing_title?: string;
  listing_highlights?: string;
  listing_bullets?: string;
  listing_description?: string;
  listing_search_terms?: string;
  listing_updated_at?: string;
}

// 新品行 = 基础资料 + 若干子级变体（变体本身不再嵌套变体）
interface ProductFormRow extends ProductBaseRow {
  variants?: ProductBaseRow[];
  /** 卡级父标题：标题旁输入，卡内所有变体共享，保存时同步产品管理 parent_title/parent_code */
  parent_title?: string;
  /** 卡级父体编码：可选择/输入已有编码合并到同一父体；留空由后端按卡分配最新 BXHS-FT 序号 */
  parent_code?: string;
}

interface FormValues {
  products: ProductFormRow[];
}

// 每行单选一个具体店铺，生成一条 {store, quantity}；多行即多个店铺。
// 后端按店铺所属分组合并生成补货单，并把店铺绑定同步到产品管理。
const rowStoreNames = (r: StoreRow): string[] => {
  const name = (r.path || "").trim();
  return name ? [name] : [];
};

// 售价货币符号：带符号字符串保留原符号；否则按店铺分组/名称推断（欧→€、英→£、美/加/澳→$），默认 ¥
const PRICE_SYMBOLS = ["$", "€", "£", "¥", "￥"];

const currencySymbolFromStoreName = (name?: string): string | undefined => {
  const s = (name || "").trim();
  if (!s) return undefined;
  if (/欧/.test(s) || /(^|[^A-Za-z])(DE|EU)([^A-Za-z]|$)/i.test(s)) return "€";
  if (/英/.test(s) || /(^|[^A-Za-z])(UK|GB)([^A-Za-z]|$)/i.test(s)) return "£";
  if (/[美加澳]/.test(s) || /(^|[^A-Za-z])(US|USA|CA|AU)([^A-Za-z]|$)/i.test(s)) return "$";
  return undefined;
};

// 解析历史售价字符串（如 "€12.99" / "$14.99"）为数值 + 符号
const parseSellingPriceRaw = (raw: unknown): { value?: number; symbol?: string } => {
  if (raw == null || raw === "") return {};
  const text = String(raw).trim();
  if (!text) return {};
  const m = text.replace(/,/g, "").match(/-?\d+(?:\.\d+)?/);
  return {
    value: m ? Number(m[0]) : undefined,
    symbol: PRICE_SYMBOLS.find((s) => text.includes(s)),
  };
};

const toPayload = (
  row: ProductBaseRow,
  developer?: string,
  hasVariant?: string,
  parent?: { title?: string; code?: string; groupKey?: string },
  sellingSymbol?: string,
): ProductDevelopmentPayload => {
  const storeRows = row.store_rows || [];
  const allStoreNames = Array.from(new Set(storeRows.flatMap(rowStoreNames)));
  const parentTitle = parent?.title?.trim();
  const parentCode = parent?.code?.trim();
  // 售价符号优先级：显式传入（编辑页沿用记录原符号） > 店铺分组推断 > ¥
  const priceSymbol = sellingSymbol
    || currencySymbolFromStoreName(storeRows.find((r) => (r.path || "").trim())?.path)
    || "¥";
  return {
  title: row.title?.trim() || "",
  product_title: row.product_title?.trim() || "",
  product_name_zh: row.product_name_zh?.trim() || "",
  category: row.category || "",
  developer: developer || "",
  urgency: row.urgency || "一般",
  color: row.color?.trim() || undefined,
  has_variant: hasVariant ?? "无变体",
  seasonality: row.seasonality || "",
  competitors: row.competitors?.trim() || "",
  purchase_price: row.purchase_price,
  selling_price: row.selling_price != null ? `${priceSymbol}${Number(row.selling_price).toFixed(2)}` : undefined,
  // 勾选的具体店铺名（含兼容的历史分组名）去重后写入关联店铺
  related_store: allStoreNames.length > 0 ? allStoreNames.join("，") : undefined,
  store_quantities: storeRows.flatMap((r) =>
    rowStoreNames(r).map((store) => ({
      store,
      quantity: r.quantity ?? 0,
      sku: (r.sku || "").trim() || undefined,
    })),
  ),
  // 卡级父标题/父体编码与同卡归组键：
  // - 显式父体编码：整卡变体合并到产品管理同一父体（可为已有编码）
  // - 父体编码留空：后端按 groupKey 为每张卡分配共享的最新 BXHS-FT-xxxxx
  parent_title: parentTitle || undefined,
  parent_code: parentCode || undefined,
  parent_group_key: parent?.groupKey,
  purchase_links: (row.purchase_items || [])
    .map((it) => (it.link || "").trim())
    .filter(Boolean),
  purchase_info: row.purchase_info?.trim() || undefined,
  purchase_items: (row.purchase_items || []).map((it) => ({
    link: (it.link || "").trim() || undefined,
    images: [],
    info: (it.info || "").trim() || undefined,
  })),
  de_keywords: row.de_keywords?.trim() || "",
  en_keywords: row.en_keywords?.trim() || "",
  au_keywords: row.au_keywords?.trim() || "",
  development_date: row.development_date ? dayjs(row.development_date).format("YYYY-MM-DD") : "",
  reference_images: [],
  warehouse_note: row.warehouse_note?.trim() || undefined,
  // 新品 Listing 内容（可编辑）
  listing_title: row.listing_title?.trim() || undefined,
  listing_highlights: row.listing_highlights?.trim() || undefined,
  listing_bullets: row.listing_bullets?.trim() || undefined,
  listing_description: row.listing_description?.trim() || undefined,
  listing_search_terms: row.listing_search_terms?.trim() || undefined,
  listing_updated_at: row.listing_updated_at || undefined,
  };
};

const requiredRule = (label: string) => [{ required: true, message: `请输入${label}` }];

// 变体（子级）空行：与新品基础字段一致，但不再嵌套变体
const emptyVariant = (): ProductBaseRow => ({
  title: "",
  product_title: "",
  product_name_zh: "",
  category: undefined as unknown as string,
  store_rows: [{ path: undefined, quantity: undefined }],
  purchase_items: [{ link: "", info: "" }],
  purchase_info: "",
  urgency: "一般",
  color: undefined,
  seasonality: undefined,
  competitors: "",
  purchase_price: undefined,
  selling_price: undefined,
  de_keywords: "",
  en_keywords: "",
  au_keywords: "",
  development_date: dayjs(),
  reference_images: [],
  warehouse_note: "",
});

// 复制内容时的深拷贝（避免复制出的行与源行共享数组/对象引用）
const cloneRow = (r: any): any => {
  const c: any = { ...r };
  if (Array.isArray(c.store_rows)) {
    c.store_rows = c.store_rows.map((s: any) => ({
      path: typeof s.path === "string" ? s.path : (Array.isArray(s.path) ? s.path[0] : undefined),
      quantity: s.quantity,
      sku: typeof s.sku === "string" ? s.sku : undefined,
    }));
  }
  if (Array.isArray(c.purchase_items)) {
    c.purchase_items = c.purchase_items.map((it: any) => ({ link: it.link, info: it.info }));
  }
  if (Array.isArray(c.reference_images)) c.reference_images = [...c.reference_images];
  return c;
};

const cloneProductRow = (row: any): any => {
  const copy = cloneRow(row);
  if (Array.isArray(row?.variants)) copy.variants = row.variants.map((v: any) => cloneRow(v));
  return copy;
};

// ==================== 店铺行 SKU 自动生成 ====================
// 规则：国家英文缩写-分组字母-排序序号（如 E-US 属 E美 → USA-E-2000）。
// 序号新规统一从 2000 起；每个「国家-字母」前缀在当前表单内各自顺序计数，
// 跨新品卡与卡内变体统一排号。输入框自动填入但可手动修改。
const SKU_START_SEQ = 2000;

interface FlatStoreRow {
  rowKey: string;
  path?: string;
}

// 按提交口径展平当前表单全部店铺行：有变体的卡只取变体行（主表单已收起），无变体取卡自身
const collectFlatStoreRows = (products: any[]): FlatStoreRow[] => {
  const out: FlatStoreRow[] = [];
  (products || []).forEach((p, pi) => {
    if (!p) return;
    const variants = Array.isArray(p.variants) ? p.variants.filter(Boolean) : [];
    if (variants.length > 0) {
      variants.forEach((v: any, vi: number) => {
        ((v?.store_rows as any[]) || []).forEach((r, si) => {
          out.push({ rowKey: `products.${pi}.variants.${vi}.store_rows.${si}`, path: r?.path });
        });
      });
    } else {
      ((p?.store_rows as any[]) || []).forEach((r, si) => {
        out.push({ rowKey: `products.${pi}.store_rows.${si}`, path: r?.path });
      });
    }
  });
  return out;
};

const StoreSkuCell: React.FC<{
  form: FormInstance;
  /** 当前店铺行在 store_rows Form.List 中的下标（用于相对 Form.Item name） */
  rowIndex: number;
  /** 当前店铺行相对表单根的完整路径，用于 watch / setFieldValue */
  rowPath: (string | number)[];
}> = ({ form, rowIndex, rowPath }) => {
  const rowKey = rowPath.join(".");
  const path = Form.useWatch([...rowPath, "path"], form) as string | undefined;
  const products = Form.useWatch(["products"], form) as any[] | undefined;
  const [prefixMap, setPrefixMap] = React.useState<Map<string, string>>(new Map());
  // 用户手动改过 SKU 后，不再被自动值覆盖；切换店铺时重置
  const manualRef = React.useRef(false);
  const prevPathRef = React.useRef<string | undefined>(undefined);

  React.useEffect(() => {
    let alive = true;
    fetchAllStores()
      .then((list) => {
        if (!alive) return;
        const m = new Map<string, string>();
        list.forEach((s) => {
          const prefix = skuPrefixFromGroupName(s.group_name);
          if (!prefix) return;
          m.set(s.name, prefix);
          if (s.group_name) m.set(s.group_name.trim(), prefix);
        });
        setPrefixMap(m);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const storeName = (path || "").trim();
  const prefix = storeName ? prefixMap.get(storeName) || skuPrefixFromGroupName(storeName) : "";

  // 当前行在同前缀序列中的次序（1 起），决定 2000+ 序号
  let ordinal = 0;
  if (prefix) {
    let seq = 0;
    for (const r of collectFlatStoreRows(products || [])) {
      const rn = (r.path || "").trim();
      if (!rn) continue;
      const rp = prefixMap.get(rn) || skuPrefixFromGroupName(rn);
      if (rp !== prefix) continue;
      seq += 1;
      if (r.rowKey === rowKey) {
        ordinal = seq;
        break;
      }
    }
  }
  const autoSku = prefix && ordinal > 0 ? `${prefix}-${SKU_START_SEQ + ordinal - 1}` : "";

  // 每次渲染后同步：切换店铺先解除手动标记；非手动状态下自动值（含增删行/变体导致的序号变化）实时回填
  React.useEffect(() => {
    if (prevPathRef.current !== path) {
      prevPathRef.current = path;
      manualRef.current = false;
    }
    if (!manualRef.current && autoSku) {
      const cur = form.getFieldValue([...rowPath, "sku"]);
      if (cur !== autoSku) form.setFieldValue([...rowPath, "sku"], autoSku);
    }
  });

  return (
    <Form.Item name={[rowIndex, "sku"]} style={{ width: 156, flex: "0 0 auto", marginBottom: 0 }}>
      <Input
        allowClear
        placeholder={prefix ? "SKU 自动生成" : "SKU 可手填"}
        title={prefix ? `前缀 ${prefix}，序号自 ${SKU_START_SEQ} 起按同前缀店铺行顺序排列；可手动修改` : "该店铺所属分组（沃尔玛/TSA/海外仓等）不支持自动编号，可手动填写 SKU"}
        onChange={() => {
          manualRef.current = true;
        }}
      />
    </Form.Item>
  );
};

// ==================== 新品 Listing 区域 ====================
// 复用「Listing 创作 - 产品选择」的 generate-from-info 接口：
// 英文标题 / 英文标题关键词 / 类目 / 产品季节性填写完整后自动生成 Listing（防抖），
// 支持「刷新重新生成」与手动修改，生成结果随新品一起保存。
const ListingPanel: React.FC<{
  form: FormInstance;
  namePath: (string | number)[];
  rootPath: (string | number)[];
}> = ({ form, namePath, rootPath }) => {
  const title = Form.useWatch([...rootPath, "title"], form) as string | undefined;
  const productTitle = Form.useWatch([...rootPath, "product_title"], form) as string | undefined;
  const category = Form.useWatch([...rootPath, "category"], form) as string | undefined;
  const seasonality = Form.useWatch([...rootPath, "seasonality"], form) as string | undefined;
  const competitors = Form.useWatch([...rootPath, "competitors"], form) as string | undefined;
  const [status, setStatus] = React.useState<"idle" | "generating" | "done" | "failed">("idle");
  const [error, setError] = React.useState("");
  const lastKeyRef = React.useRef("");
  const busyRef = React.useRef(false);
  const timerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);

  const inputKey = React.useMemo(() => JSON.stringify([
    (title || "").trim(),
    (productTitle || "").trim(),
    (category || "").trim(),
    (seasonality || "").trim(),
    (competitors || "").trim().toUpperCase(),
  ]), [title, productTitle, category, seasonality, competitors]);

  const doGenerate = React.useCallback(async (force = false) => {
    const t = (title || "").trim();
    const kw = (productTitle || "").trim();
    const cat = (category || "").trim();
    const sea = (seasonality || "").trim();
    if (!t || !kw || !cat || !sea) {
      if (force) message.warning("请先填写完整：英文标题、英文标题关键词、类目、产品季节性");
      return;
    }
    if (busyRef.current) return;
    if (!force && lastKeyRef.current === inputKey) return;
    busyRef.current = true;
    setStatus("generating");
    setError("");
    try {
      const resp = await listingGenerationApi.generateFromInfo({
        title: t,
        keywords: kw,
        category: cat,
        seasonality: sea,
        competitors: (competitors || "").trim(),
        site: "US",
      });
      if (!resp.data?.success) {
        throw new Error(resp.data?.message || "Listing 生成失败");
      }
      const d: any = resp.data.data || {};
      const bullets = Array.isArray(d.bullet_points) ? d.bullet_points.join("\n") : String(d.bullet_points || "");
      const setv = (k: string, v: any) => form.setFieldValue([...rootPath, k], v);
      setv("listing_title", t);
      setv("listing_highlights", d.item_highlights || "");
      setv("listing_bullets", bullets);
      setv("listing_description", d.product_description || "");
      setv("listing_search_terms", d.search_terms || kw);
      setv("listing_updated_at", dayjs().format("YYYY-MM-DD HH:mm:ss"));
      lastKeyRef.current = inputKey;
      setStatus("done");
    } catch (e: any) {
      const msg = e?.response?.data?.message || e?.response?.data?.detail || e?.message || "Listing 生成失败";
      setError(String(msg));
      setStatus("failed");
      if (force) message.error(String(msg));
    } finally {
      busyRef.current = false;
    }
  }, [title, productTitle, category, seasonality, competitors, inputKey, form, rootPath]);

  // 必填参数填写完整后自动生成（防抖 1.2s）；源参数变更时重新生成
  React.useEffect(() => {
    if (!title?.trim() || !productTitle?.trim() || !category?.trim() || !seasonality?.trim()) return;
    if (lastKeyRef.current === inputKey) return;
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => { doGenerate(false); }, 1200);
    return () => { if (timerRef.current) { clearTimeout(timerRef.current); timerRef.current = null; } };
  }, [inputKey, title, productTitle, category, seasonality, doGenerate]);

  const resolved = !!(title?.trim() && productTitle?.trim() && category?.trim() && seasonality?.trim());
  return (
    <div style={{ borderTop: "1px solid #f1f5f9", paddingTop: 16, marginTop: 2, marginBottom: 8 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10, flexWrap: "wrap" }}>
        <Text strong>Listing 内容（AI 自动生成，可修改）</Text>
        {status === "generating" && <Tag color="processing" style={{ margin: 0 }}>生成中…</Tag>}
        {status === "done" && <Tag color="success" style={{ margin: 0 }}>已生成</Tag>}
        {status === "failed" && <Tag color="error" style={{ margin: 0 }}>生成失败</Tag>}
        {status === "idle" && !resolved && (
          <Text type="secondary" style={{ fontSize: 12 }}>填完英文标题、英文标题关键词、类目、产品季节性后自动生成</Text>
        )}
        <Button size="small" loading={status === "generating"} onClick={() => doGenerate(true)} style={{ marginLeft: "auto" }}>
          刷新重新生成
        </Button>
      </div>
      {error && <Alert type="warning" showIcon message={`Listing 生成失败：${error}`} style={{ marginBottom: 8 }} />}
      <Row gutter={[16, 0]}>
        <Col span={24}>
          <Form.Item name={[...namePath, "listing_title"]} label="Listing 标题 Title">
            <Input placeholder="自动带入英文标题，可修改" />
          </Form.Item>
        </Col>
        <Col span={24}>
          <Form.Item name={[...namePath, "listing_highlights"]} label="产品亮点 Highlights">
            <Input.TextArea rows={2} placeholder="AI 生成的产品亮点" />
          </Form.Item>
        </Col>
        <Col span={24}>
          <Form.Item name={[...namePath, "listing_bullets"]} label="五点描述 Bullet Points（每行一条）">
            <Input.TextArea rows={5} placeholder="AI 生成，可修改" />
          </Form.Item>
        </Col>
        <Col span={24}>
          <Form.Item name={[...namePath, "listing_description"]} label="产品描述 Description">
            <Input.TextArea rows={4} placeholder="AI 生成，可修改" />
          </Form.Item>
        </Col>
        <Col span={24}>
          <Form.Item name={[...namePath, "listing_search_terms"]} label="后台搜索词 Search Terms">
            <Input.TextArea rows={2} placeholder="默认使用英文标题关键词，可修改" />
          </Form.Item>
        </Col>
      </Row>
    </div>
  );
};

// ==================== 颜色下拉：基础色板 + 可新增自定义颜色 ====================
// 新增的颜色在当前添加页的所有颜色下拉（含各变体行）间共享；
// 已保存到记录的自定义颜色本身随 color 字段落库，回显时动态补入选项。
let extraColors: string[] = [];
const colorListeners = new Set<() => void>();
const emitColorsChange = () => colorListeners.forEach((l) => l());

const addCustomColor = (raw: string): string => {
  const c = (raw || "").trim();
  if (!c) return "";
  if (![...COLOR_OPTIONS, ...extraColors].some((x) => x === c)) {
    extraColors = [...extraColors, c];
    emitColorsChange();
  }
  return c;
};

const useColorOptions = (): string[] => {
  const extras = React.useSyncExternalStore(
    (cb) => {
      colorListeners.add(cb);
      return () => { colorListeners.delete(cb); };
    },
    () => extraColors,
  );
  return React.useMemo(() => [...COLOR_OPTIONS, ...extras], [extras]);
};

const ColorSelect: React.FC<{
  value?: string;
  onChange?: (value?: string) => void;
}> = ({ value, onChange }) => {
  const allColors = useColorOptions();
  const [keyword, setKeyword] = React.useState("");
  const kw = keyword.trim();
  const kwLower = kw.toLowerCase();

  // 当前值若不在选项中（历史数据/其他入口写入），补一条保证回显
  const options = React.useMemo(() => {
    const list = allColors.map((c) => ({ label: c, value: c }));
    const v = (value || "").trim();
    if (v && !allColors.includes(v)) list.unshift({ label: v, value: v });
    if (kwLower) return list.filter((o) => o.label.toLowerCase().includes(kwLower));
    return list;
  }, [allColors, value, kwLower]);

  const canAdd = !!kw && ![...allColors, (value || "").trim()]
    .some((c) => c.toLowerCase() === kwLower);

  const applyAdd = () => {
    const c = addCustomColor(kw);
    if (c) {
      onChange?.(c);
      setKeyword("");
    }
  };

  return (
    <Select
      allowClear
      showSearch
      searchValue={keyword}
      filterOption={false}
      placeholder="选择颜色，或输入新颜色"
      value={value}
      options={options}
      onSearch={setKeyword}
      onDropdownVisibleChange={(open) => { if (!open) setKeyword(""); }}
      onChange={(v?: string) => {
        onChange?.(v ?? undefined);
        setKeyword("");
      }}
      onInputKeyDown={(e) => {
        // 输入新颜色后直接回车等同于点「新增颜色」
        if (e.key === "Enter" && canAdd) {
          e.preventDefault();
          applyAdd();
        }
      }}
      dropdownRender={(menu) => (
        <>
          {menu}
          {canAdd && (
            <div
              style={{ padding: "6px 12px", borderTop: "1px solid #f0f0f0", color: "#1677ff", cursor: "pointer", fontSize: 13 }}
              onMouseDown={(e) => e.preventDefault()}
              onClick={applyAdd}
            >
              <Plus size={13} style={{ marginRight: 6, verticalAlign: "-2px" }} />
              新增颜色「{kw}」
            </div>
          )}
        </>
      )}
    />
  );
};

// 新品与变体共用的表单字段；namePath 为相对当前 Form.List 上下文的名称前缀；
// rootPath 为相对表单根 products 的路径，供店铺行 SKU 单元格 watch/赋值使用
const ProductFields: React.FC<{
  form: FormInstance;
  namePath: (string | number)[];
  rootPath: (string | number)[];
  /** 售价货币符号覆盖（编辑商品时沿用记录原符号，如 € / $） */
  sellingSymbol?: string;
}> = ({ form, namePath, rootPath, sellingSymbol }) => {
  // 颜色条件必填的唯一判定：变体行（rootPath=['products', i, 'variants', j]）必填，
  // 普通新品主表单（rootPath=['products', i]）选填。同一条件同时驱动必填星号与校验规则。
  const isVariantRow = rootPath.length === 4 && rootPath[2] === "variants";
  // 售价输入框符号：覆盖值 > 按已选店铺分组推断 > ¥
  const watchedStoreRows = Form.useWatch([...rootPath, "store_rows"], form) as StoreRow[] | undefined;
  const priceSymbol = sellingSymbol
    || currencySymbolFromStoreName((watchedStoreRows || []).find((r) => (r?.path || "").trim())?.path)
    || "¥";
  return (
  <>
    <Row gutter={[16, 0]}>
      <Col xs={24} md={8}>
        <Form.Item name={[...namePath, "title"]} label="英文标题" rules={[...requiredRule("英文标题"), { max: 75, message: "英文标题不能超过 75 个字符" }]}>
          <Input placeholder="只填英文" showCount maxLength={75} />
        </Form.Item>
      </Col>
      <Col xs={24} md={8}>
        <Form.Item name={[...namePath, "product_title"]} label="英文标题关键词" rules={requiredRule("英文标题关键词")}>
          <Input.TextArea rows={1} placeholder="只填英文，多个关键词用逗号分隔" />
        </Form.Item>
      </Col>
      <Col xs={24} md={8}>
        <Form.Item name={[...namePath, "product_name_zh"]} label="产品中文名称" rules={requiredRule("产品中文名称")}>
          <Input placeholder="产品中文名称" />
        </Form.Item>
      </Col>
      <Col xs={24} md={8}>
        <Form.Item name={[...namePath, "category"]} label="类目" rules={[{ required: true, message: "请选择类目" }]}>
          <Select showSearch optionFilterProp="label" placeholder="选择商品类目" options={CATEGORY_OPTIONS} />
        </Form.Item>
      </Col>
      <Col xs={24} md={8}>
        <Form.Item
          name={[...namePath, "color"]}
          label="颜色"
          tooltip={isVariantRow ? "变体必须选择颜色；下拉中没有的颜色可直接输入并新增" : "选填；下拉中没有的颜色可直接输入并新增"}
          rules={isVariantRow ? [{ required: true, message: "变体必须选择颜色" }] : []}
        >
          <ColorSelect />
        </Form.Item>
      </Col>
      <Col xs={24} md={8}>
        <Form.Item name={[...namePath, "seasonality"]} label="产品季节性" rules={[{ required: true, message: "请选择产品季节性" }]}>
          <Select showSearch optionFilterProp="label" placeholder="请选择季节性" options={SEASONALITY_OPTIONS} />
        </Form.Item>
      </Col>
      <Col xs={24} md={8}>
        <Form.Item name={[...namePath, "urgency"]} label="产品紧急度" rules={[{ required: true, message: "请选择紧急度" }]}>
          <Select options={URGENCY_OPTIONS} />
        </Form.Item>
      </Col>
      <Col xs={24} md={8}>
        <Form.Item name={[...namePath, "development_date"]} label="日期" rules={[{ required: true, message: "请选择日期" }]}>
          <DatePicker style={{ width: "100%" }} />
        </Form.Item>
      </Col>
    </Row>

    <div style={{ borderTop: "1px solid #f1f5f9", paddingTop: 16, marginTop: 2 }}>
      <Text strong style={{ display: "block", marginBottom: 12 }}>价格与市场</Text>
      <Row gutter={[16, 0]}>
        <Col xs={24} sm={8}><Form.Item name={[...namePath, "purchase_price"]} label="进货价"><InputNumber min={0} precision={2} addonBefore="¥" style={{ width: "100%" }} /></Form.Item></Col>
        <Col xs={24} sm={8}><Form.Item name={[...namePath, "selling_price"]} label="售价"><InputNumber min={0} precision={2} addonBefore={priceSymbol} style={{ width: "100%" }} /></Form.Item></Col>
        <Col xs={24} sm={8}><Form.Item name={[...namePath, "competitors"]} label="竞品ASIN"><Input placeholder="多个 ASIN 用逗号分隔" /></Form.Item></Col>
      </Row>
    </div>

    <div style={{ borderTop: "1px solid #f1f5f9", paddingTop: 16, marginTop: 2 }}>
      <Text strong style={{ display: "block", marginBottom: 12 }}>采购信息与关联店铺</Text>
      <Row gutter={[20, 0]}>
        <Col xs={24} md={14}>
          <Form.List name={[...namePath, "purchase_items"]}>
            {(itemFields, { add: addItem, remove: removeItem }) => (
              <>
                {itemFields.map((pf) => (
                  <div
                    key={pf.key}
                    style={{
                      border: "1px solid #f1f5f9",
                      borderRadius: 8,
                      padding: "12px 14px 4px",
                      marginBottom: 10,
                      background: "#fafbfc",
                    }}
                  >
                    <Form.Item
                      name={[pf.name, "link"]}
                      label={<Text type="secondary" style={{ fontSize: 12 }}>采购链接 {pf.name + 1}</Text>}
                      style={{ marginBottom: 10 }}
                    >
                      <Input placeholder="粘贴采购链接（1688/淘宝等）" allowClear />
                    </Form.Item>
                    <Form.Item
                      name={[pf.name, "info"]}
                      label={<Text type="secondary" style={{ fontSize: 12 }}>对应采购信息</Text>}
                      style={{ marginBottom: 10 }}
                    >
                      <Input.TextArea rows={2} maxLength={2000} placeholder="该链接对应的供应商、交期、质量要求等信息" />
                    </Form.Item>
                    {itemFields.length > 1 && (
                      <div style={{ textAlign: "right", paddingBottom: 6 }}>
                        <Button type="text" danger size="small" icon={<MinusCircle size={15} />} onClick={() => removeItem(pf.name)}>
                          删除该组
                        </Button>
                      </div>
                    )}
                  </div>
                ))}
                <Button
                  type="dashed"
                  size="small"
                  icon={<PlusCircle size={15} />}
                  onClick={() => addItem({ link: "", info: "" })}
                >
                  添加链接
                </Button>
              </>
            )}
          </Form.List>
          <Form.Item name={[...namePath, "purchase_info"]} label="采购信息" style={{ marginTop: 14 }}>
            <Input.TextArea rows={3} maxLength={2000} showCount placeholder="供应商、交期、质量要求等采购信息" />
          </Form.Item>
        </Col>
        <Col xs={24} md={10}>
          <Text type="secondary" style={{ fontSize: 12, display: "block", marginBottom: 8 }}>
            关联店铺、SKU 与采购数量：每行单选一个具体店铺（如 E-US 属「E美」分组），选择后按「国家缩写-分组字母-序号」自动生成 SKU（如 USA-E-2000，序号从 2000 起，可手动修改）；需要多个店铺时点「添加店铺行」。保存后店铺与 SKU 自动同步到产品管理的平台商品，并按店铺所属分组生成补货单。
            <Text strong style={{ color: "#1677ff" }}>同时会按每个店铺的站点（德/法/意/西/日等）把英文 Listing 自动翻译成对应语言，回传到产品管理该店铺对应的平台信息行；人工编辑过的译文不会被自动覆盖。</Text>
          </Text>
          <Form.List name={[...namePath, "store_rows"]}>
            {(storeFields, { add: addStore, remove: removeStore }) => (
              <>
                {storeFields.map((sf) => (
                  <div key={sf.key} style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 8, alignItems: "flex-start" }}>
                    <Form.Item
                      name={[sf.name, "path"]}
                      style={{ flex: "1 1 180px", minWidth: 160, marginBottom: 0 }}
                    >
                      <StoreGroupPicker />
                    </Form.Item>
                    <StoreSkuCell
                      form={form}
                      rowIndex={sf.name}
                      rowPath={[...rootPath, "store_rows", sf.name]}
                    />
                    <Form.Item
                      name={[sf.name, "quantity"]}
                      style={{ width: 104, flex: "0 0 auto", marginBottom: 0 }}
                    >
                      <InputNumber min={0} precision={0} placeholder="采购数量" style={{ width: "100%" }} />
                    </Form.Item>
                    {storeFields.length > 1 && (
                      <Button type="text" danger icon={<MinusCircle size={15} />} onClick={() => removeStore(sf.name)} />
                    )}
                  </div>
                ))}
                <Button
                  type="dashed"
                  size="small"
                  icon={<PlusCircle size={15} />}
                  onClick={() => addStore({ path: undefined, quantity: undefined, sku: undefined })}
                >
                  添加店铺行
                </Button>
              </>
            )}
          </Form.List>
        </Col>
      </Row>
    </div>

    <div style={{ borderTop: "1px solid #f1f5f9", paddingTop: 16, marginTop: 2 }}>
      <Text strong style={{ display: "block", marginBottom: 12 }}>多语言资料</Text>
      <Row gutter={[16, 0]}>
        <Col xs={24} md={8}><Form.Item name={[...namePath, "de_keywords"]} label="德语关键词"><Input.TextArea rows={2} placeholder="德语关键词，用逗号分隔" /></Form.Item></Col>
        <Col xs={24} md={8}><Form.Item name={[...namePath, "en_keywords"]} label="英语关键词"><Input.TextArea rows={2} placeholder="英语关键词，用逗号分隔" /></Form.Item></Col>
        <Col xs={24} md={8}><Form.Item name={[...namePath, "au_keywords"]} label="澳洲关键词"><Input.TextArea rows={2} placeholder="澳洲关键词，用逗号分隔" /></Form.Item></Col>
      </Row>
    </div>

    <div style={{ borderTop: "1px solid #f1f5f9", paddingTop: 16 }}>
      <Form.Item name={[...namePath, "warehouse_note"]} label="仓库备注" style={{ marginBottom: 0 }}>
        <Input.TextArea rows={2} placeholder="填写仓库备注（保存后仓库人员可在 KPI 提醒中跳转上传六面图）" />
      </Form.Item>
    </div>

    <ListingPanel form={form} namePath={namePath} rootPath={rootPath} />
  </>
  );
};

// 新品卡片标题：输入产品中文名后自动改为中文名，并在旁边显示变体数量
// 父体编码下拉框：可选已有父体编码（整卡变体合并到产品管理相同父体编码下），
// 也可直接输入任意编码；右侧刷新按钮复用产品管理编辑弹窗「填入最新」接口，取最新可用 BXHS-FT 序号。
const ParentCodeSelect: React.FC<{
  value?: string;
  onChange?: (value?: string) => void;
}> = ({ value, onChange }) => {
  const [options, setOptions] = React.useState<{ value: string; label: React.ReactNode }[]>([]);
  const [loading, setLoading] = React.useState(false);

  const loadCodes = React.useCallback(async (keyword?: string) => {
    setLoading(true);
    try {
      const res = await productsApi.getParentCodes(keyword);
      const codes: { code: string; parent_title: string }[] = res.data?.codes || [];
      setOptions(
        codes.map((c) => ({
          value: c.code,
          label: (
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
              <span style={{ fontFamily: "ui-monospace, Consolas, monospace", fontSize: 12 }}>{c.code}</span>
              {c.parent_title ? (
                <span style={{ color: "#999", fontSize: 12, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 170 }}>
                  {c.parent_title}
                </span>
              ) : null}
            </div>
          ),
        })),
      );
    } catch {
      // 下拉数据加载失败不阻塞手动输入
      setOptions([]);
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => {
    loadCodes();
  }, [loadCodes]);

  const fillLatest = async (e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      const res = await productsApi.getLatestParentCode();
      const code = res.data?.code || "";
      if (!code) {
        message.warning("暂无可用父体编码");
        return;
      }
      onChange?.(code);
      message.success(`已填入最新父体编码 ${code}`);
    } catch {
      message.error("获取最新父体编码失败，请稍后重试");
    }
  };

  return (
    <Space.Compact style={{ width: 268 }} onClick={(e) => e.stopPropagation()}>
      <AutoComplete
        size="small"
        style={{ width: 236 }}
        value={value}
        onChange={(v) => onChange?.(v ? v : undefined)}
        options={options}
        notFoundContent={loading ? <Spin size="small" /> : null}
        allowClear
        showSearch
        placeholder="父体编码（选填，可输入）"
        title="选择或输入父体编码：整卡新品（含全部变体）将合并到产品管理相同父体编码下；留空保存时自动分配最新 BXHS-FT 序号"
        filterOption={(input, option) =>
          String(option?.value ?? "").toLowerCase().includes(input.toLowerCase())
        }
        onDropdownVisibleChange={(open) => {
          if (open) loadCodes(value);
        }}
      />
      <Tooltip title="填入最新父体编码（下一个 BXHS-FT 序号，与产品管理编辑里的「填入最新」一致）">
        <Button size="small" icon={<RefreshCw size={13} />} onClick={fillLatest} />
      </Tooltip>
    </Space.Compact>
  );
};

const ProductCardTitle: React.FC<{ form: FormInstance; name: number; index: number }> = ({ form, name, index }) => {
  const nameZh = Form.useWatch(["products", name, "product_name_zh"], form) as string | undefined;
  const firstVariantNameZh = Form.useWatch(["products", name, "variants", 0, "product_name_zh"], form) as string | undefined;
  const variants = Form.useWatch(["products", name, "variants"], form);
  const count = Array.isArray(variants) ? variants.length : 0;
  // 转为变体模式后主表单已卸载，标题跟随变体 1 的中文名
  const title = (count > 0 ? firstVariantNameZh || "" : nameZh || "").trim() || `新品 ${index + 1}`;
  return (
    <Space size={8} wrap>
      <span style={{ color: "#1677ff", fontWeight: 600 }}>{title}</span>
      {/* 卡级父标题：卡内所有变体共用，保存时写产品管理 parent_title */}
      <Form.Item name={[name, "parent_title"]} noStyle>
        <Input
          size="small"
          allowClear
          style={{ width: 190 }}
          placeholder="父标题（变体共用，选填）"
          title="填写后保存到产品管理的父标题；若选择了已有父体编码，通常无需重复填写"
          onClick={(e) => e.stopPropagation()}
        />
      </Form.Item>
      {/* 卡级父体编码：选已有编码合并变体，或留空由后端按卡自动分配最新序号 */}
      <Form.Item name={[name, "parent_code"]} noStyle>
        <ParentCodeSelect />
      </Form.Item>
      <Tag color={count > 0 ? "purple" : "default"} style={{ marginInlineEnd: 0 }}>{count} 个变体</Tag>
      <Text type="secondary">基础资料与上新信息</Text>
    </Space>
  );
};

// 变体标题旁显示变体自己的产品中文名（如已填写）
const VariantNameWatcher: React.FC<{ form: FormInstance; path: (string | number)[] }> = ({ form, path }) => {
  const nameZh = Form.useWatch([...path, "product_name_zh"], form) as string | undefined;
  const text = (nameZh || "").trim();
  return text ? <Text type="secondary">{text}</Text> : null;
};

// 新品主表单：仅在「还没有任何变体」时挂载。
// 首次点「添加变体」后当前内容整体转入变体 1，主表单卸载避免重复填写与重复校验
// （antd Form preserve 默认保留 store 中的值；删除最后一个变体时会把内容写回主表单）。
const ParentProductFields: React.FC<{ form: FormInstance; name: number; sellingSymbol?: string }> = ({ form, name, sellingSymbol }) => {
  const variants = Form.useWatch(["products", name, "variants"], form);
  if (Array.isArray(variants) && variants.length > 0) return null;
  return (
    <div style={{ order: 2 }}>
      <ProductFields form={form} namePath={[name]} rootPath={["products", name]} sellingSymbol={sellingSymbol} />
    </div>
  );
};

const ProductDevelopmentCreate: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const warehouseRecordId = searchParams.get("record"); // KPI 通知跳转：仓库针对已有新品上传六面图
  const selectionId = searchParams.get("selection"); // 选品审批跳转：预填选品申请信息，保存后自动创建产品与补货单
  const editRecordId = searchParams.get("edit"); // 开发机器人列表「编辑商品信息」：复用本页整页表单编辑单条记录
  const { user } = useAuth();
  const [form] = Form.useForm<FormValues>();
  const [saving, setSaving] = React.useState(false);
  const [warehouseRecord, setWarehouseRecord] = React.useState<DevelopmentProject | null>(null);
  const [warehouseLoading, setWarehouseLoading] = React.useState(false);
  const [warehouseNotFound, setWarehouseNotFound] = React.useState(false);
  const [sixFaceImages, setSixFaceImages] = React.useState<string[]>([]);
  const [sizeImages, setSizeImages] = React.useState<string[]>([]);
  const [flatImages, setFlatImages] = React.useState<string[]>([]);
  const [warehouseNote, setWarehouseNote] = React.useState("");
  // 模板导入
  const [importOpen, setImportOpen] = React.useState(false);
  const [importing, setImporting] = React.useState(false);
  const [importResult, setImportResult] = React.useState<{ created: number; failed?: number; errors: { row: number; msg: string }[] } | null>(null);
  // 变体折叠状态：key = `${新品 field.key}-${变体 field.key}`
  const [collapsedVariants, setCollapsedVariants] = React.useState<Record<string, boolean>>({});
  // 编辑商品信息模式：详情加载完成后用 initialValues 挂载整张表单（与新增页完全相同的字段与布局）
  const [editLoading, setEditLoading] = React.useState(false);
  const [editNotFound, setEditNotFound] = React.useState(false);
  const [editInitialRow, setEditInitialRow] = React.useState<ProductFormRow | null>(null);
  const [editOrigin, setEditOrigin] = React.useState<DevelopmentProject | null>(null);
  // 编辑记录原售价的货币符号（如 € / $），保存时沿用，避免被覆盖成 ¥
  const [editSellingSymbol, setEditSellingSymbol] = React.useState<string | undefined>(undefined);

  const handleDownloadTemplate = async () => {
    try {
      const res = await developmentBotApi.downloadImportTemplate();
      const blob = new Blob([res.data], {
        type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "新品导入模板.xlsx";
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "模板下载失败，请稍后重试");
    }
  };

  const handleImportFile = async (file: File) => {
    setImporting(true);
    setImportResult(null);
    try {
      // 解析模板为草稿行，填入表单供编辑确认后再保存发布（不入库、不推送通知）
      const res = await developmentBotApi.parseImportProjects(file);
      const data = res.data?.data || { rows: [], failed: 0, errors: [] };
      if (data.failed > 0) {
        setImportResult({ created: 0, failed: data.failed, errors: data.errors || [] });
        message.warning(`${data.errors?.length || 0} 行校验未通过，已跳过；其余将填入表单`);
      }
      const rows = (data.rows || []) as any[];
      if (rows.length === 0) {
        if (data.failed === 0) message.warning("模板中没有可导入的数据行");
        return false;
      }
      const mapped: ProductFormRow[] = rows.map((r) => ({
        title: r.title || "",
        product_title: r.product_title || "",
        product_name_zh: r.product_name_zh || "",
        category: r.category,
        variants: [],
        store_rows: (r.store_quantities || []).map((s: any) => ({ path: s.store, quantity: s.quantity || undefined })),
        purchase_items: (r.purchase_items || []).map((it: any) => ({ link: it.link || "", images: [], info: it.info || "" })),
        purchase_info: "",
        urgency: r.urgency || "一般",
        seasonality: r.seasonality || undefined,
        competitors: r.competitors || "",
        purchase_price: r.purchase_price ?? undefined,
        selling_price: undefined,
        de_keywords: r.de_keywords || "",
        en_keywords: r.en_keywords || "",
        au_keywords: r.au_keywords || "",
        development_date: r.development_date ? dayjs(r.development_date) : dayjs(),
        reference_images: [],
        warehouse_note: r.warehouse_note || "",
      }));
      form.setFieldsValue({ products: mapped });
      setImportOpen(false);
      message.success(`已解析 ${rows.length} 条新品草稿，请在表单中检查编辑后保存发布`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "解析失败，请检查文件格式");
    } finally {
      setImporting(false);
    }
    return false; // 阻止 antd Upload 自动上传
  };

  // 仓库回填模式：加载已有新品记录
  React.useEffect(() => {
    if (!warehouseRecordId) return;
    setWarehouseLoading(true);
    developmentBotApi
      .getDetail(warehouseRecordId)
      .then((res) => {
        if (res.data?.success && res.data.data) {
          const item = res.data.data;
          setWarehouseRecord(item);
          setSixFaceImages(item.six_face_images || []);
          setSizeImages(item.size_images || []);
          setFlatImages(item.flat_images || []);
          setWarehouseNote(item.warehouse_note || "");
        } else {
          setWarehouseNotFound(true);
        }
      })
      .catch(() => setWarehouseNotFound(true))
      .finally(() => setWarehouseLoading(false));
  }, [warehouseRecordId]);

  const emptyRow = (): ProductFormRow => ({ ...emptyVariant(), variants: [] });

  // 选品审批跳转：加载选品申请信息预填第一行（数量按拼团成员分组汇总，与审批生成补货单同口径）
  const [selectionInfo, setSelectionInfo] = React.useState<any>(null);
  React.useEffect(() => {
    if (!selectionId) return;
    productSelectionApi.getById(Number(selectionId))
      .then((res) => {
        if (!res.data?.success || !res.data.data) {
          message.warning("未找到关联的选品记录，请手动填写");
          return;
        }
        const it = res.data.data;
        setSelectionInfo(it);
        const qtyByName: Record<string, number> = {};
        ((it.group_members || []) as any[]).forEach((m) => {
          const n = m.store_group_name;
          if (!n) return;
          qtyByName[n] = (qtyByName[n] || 0) + (m.quantity || 0);
        });
        const storeRows: StoreRow[] = Object.keys(qtyByName).length > 0
          ? Object.entries(qtyByName).map(([n, q]) => ({ path: n, quantity: q }))
          : ((it.store_group_names || []) as string[]).map((n) => ({ path: n, quantity: it.purchase_quantity ?? undefined }));
        form.setFieldsValue({
          products: [{
            title: it.product_title || "",
            product_title: (Array.isArray(it.keywords) && it.keywords.length ? it.keywords.join("，") : it.product_title) || "",
            product_name_zh: "",
            category: undefined as unknown as string,
            variants: [],
            store_rows: storeRows.length > 0 ? storeRows : [{ path: undefined, quantity: undefined }],
            purchase_items: [{
              link: it.ali_1688_url || (it.ali_1688_urls && it.ali_1688_urls[0]) || "",
              images: it.apply_images || [],
              info: it.apply_remark || "",
            }],
            purchase_info: "",
            urgency: "一般",
            seasonality: undefined,
            competitors: it.asin || "",
            purchase_price: it.purchase_price ?? undefined,
            selling_price: it.price ?? undefined,
            de_keywords: "",
            en_keywords: "",
            au_keywords: "",
            development_date: dayjs(),
            reference_images: [],
            warehouse_note: "",
            site_owners: [],
          }],
        });
      })
      .catch(() => message.warning("加载选品申请信息失败，可手动填写"));
  }, [selectionId]);

  // 编辑商品信息模式：拉取开发新品详情，映射为添加页同构的单卡表单行
  React.useEffect(() => {
    if (!editRecordId) return;
    setEditLoading(true);
    developmentBotApi
      .getDetail(editRecordId)
      .then((res) => {
        const item = res.data?.success ? res.data.data : null;
        if (!item) {
          setEditNotFound(true);
          return;
        }
        setEditOrigin(item);
        const storeRows: StoreRow[] = [];
        const sqs: any[] = Array.isArray(item.store_quantities) ? item.store_quantities : [];
        sqs.forEach((s) => {
          if (s && s.store) storeRows.push({ path: String(s.store), quantity: s.quantity ?? undefined, sku: s.sku ? String(s.sku) : undefined });
        });
        if (storeRows.length === 0 && item.related_store) {
          String(item.related_store).split(/[,，、]/).map((s) => s.trim()).filter(Boolean)
            .forEach((n) => storeRows.push({ path: n, quantity: undefined }));
        }
        if (storeRows.length === 0) storeRows.push({ path: undefined, quantity: undefined });

        const purchaseItems: PurchaseItem[] = Array.isArray(item.purchase_items) && item.purchase_items.length > 0
          ? item.purchase_items.map((it: any) => ({ link: it?.link || "", info: it?.info || "" }))
          : [{ link: "", info: "" }];

        const parsedSelling = parseSellingPriceRaw((item as any).selling_price);
        setEditSellingSymbol(parsedSelling.symbol);

        const row: ProductFormRow = {
          ...emptyVariant(),
          title: item.title || "",
          product_title: item.keywords || "",
          product_name_zh: item.product_name_zh || "",
          category: (item.category as string) || (undefined as unknown as string),
          color: item.color || undefined,
          urgency: item.urgency || "一般",
          seasonality: item.seasonality || undefined,
          competitors: item.competitors || "",
          purchase_price: item.purchase_price ?? undefined,
          selling_price: parsedSelling.value,
          de_keywords: item.de_keywords || "",
          en_keywords: item.en_keywords || "",
          au_keywords: item.au_keywords || "",
          development_date: item.development_date ? dayjs(item.development_date) : dayjs(),
          warehouse_note: item.warehouse_note || "",
          purchase_info: item.purchase_info || "",
          listing_title: item.listing_title || "",
          listing_highlights: item.listing_highlights || "",
          listing_bullets: item.listing_bullets || "",
          listing_description: item.listing_description || "",
          listing_search_terms: item.listing_search_terms || "",
          listing_updated_at: item.listing_updated_at || undefined,
          parent_title: (item as any).parent_title || "",
          parent_code: (item as any).parent_code || "",
          store_rows: storeRows,
          purchase_items: purchaseItems,
          variants: [],
        };
        setEditInitialRow(row);
      })
      .catch(() => setEditNotFound(true))
      .finally(() => setEditLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editRecordId]);

  const handleEditSubmit = async (values: FormValues) => {
    const row = values.products?.[0];
    if (!row || !editRecordId) return;
    const parent = {
      title: (row.parent_title || "").trim() || undefined,
      code: (row.parent_code || "").trim() || undefined,
      // 编辑单条记录不做按卡自动分配：父码留空就保持原状（后端 PUT 仅在显式传值时更新）
      groupKey: undefined,
    };
    const payload = toPayload(row, user?.nickname || undefined, editOrigin?.has_variant || "无变体", parent, editSellingSymbol) as ProductDevelopmentPayload & {
      parent_title?: string; parent_code?: string; color?: string | null;
    };
    // 编辑页所见即所得：输入框清空时显式提交空串/null，使后端同步清空 products 对应字段
    payload.parent_title = (row.parent_title || "").trim();
    payload.parent_code = (row.parent_code || "").trim();
    payload.color = (row.color || "").trim() ? (row.color || "").trim() : null;
    setSaving(true);
    try {
      await developmentBotApi.update(editRecordId, payload);
      message.success("商品信息已更新");
      navigate("/development");
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setSaving(false);
    }
  };

  const handleWarehouseSave = async () => {
    if (!warehouseRecord) return;
    if (sixFaceImages.length > 6) {
      message.error("六面图最多上传6张，请重新上传");
      return;
    }
    const missing: string[] = [];
    if (sixFaceImages.length < 6) missing.push(`六面图上传（需6张，当前${sixFaceImages.length}张）`);
    if (sizeImages.length === 0) missing.push("尺寸图上传");
    if (flatImages.length === 0) missing.push("平铺图上传");
    if (missing.length > 0) {
      message.error(`缺少${missing.join("、")}，请重新上传`);
      return;
    }
    setSaving(true);
    try {
      await developmentBotApi.updateWarehouse(warehouseRecord.record_id, {
        six_face_images: sixFaceImages,
        size_images: sizeImages,
        flat_images: flatImages,
        warehouse_note: warehouseNote.trim() || undefined,
      });
      message.success("六面图、尺寸图、平铺图与仓库备注已保存");
      navigate("/development");
    } catch (e: any) {
      const detail = e?.response?.data?.detail;
      const reason = typeof detail === "string" && detail ? detail : detail ? JSON.stringify(detail) : "网络异常";
      message.error(`保存失败：${reason}${reason.includes("请重新上传") ? "" : "，请重新上传"}`);
    } finally {
      setSaving(false);
    }
  };

  const handleSubmit = async (values: FormValues) => {
    // 展开提交：未添加变体的卡片提交新品自身；添加变体后卡片内容已转入变体，只提交变体；
    // 多变体时变体 1 标记 has_variant=有变体，其余记录标记为无变体。
    const payloads: ProductDevelopmentPayload[] = [];
    (values.products || []).forEach((row, cardIdx) => {
      const parentTitle = (row.parent_title || "").trim();
      const parentCode = (row.parent_code || "").trim();
      const variants = (Array.isArray(row.variants) ? row.variants : []).filter(Boolean);
      // 父体编码规则：
      // - 添加了变体的卡：父码留空时后端按 groupKey 为整卡变体自动分配最新 BXHS-FT 序号；
      // - 未添加变体的卡：不自动分配，仅当用户显式选择/输入父体编码时透传合并到已有父体。
      const parent = {
        title: parentTitle || undefined,
        code: parentCode || undefined,
        groupKey: variants.length > 0 ? `card-${cardIdx + 1}-${Date.now()}` : undefined,
      };
      if (variants.length === 0) {
        // 未添加变体：提交新品自身
        payloads.push(toPayload(row, user?.nickname || undefined, "无变体", parent));
      } else {
        // 已转为变体模式：主表单已收起，只提交各变体；
        // 变体 1 作为该产品的主记录，存在 2 个及以上变体时标记「有变体」，其余变体标记「无变体」
        variants.forEach((v, i) =>
          payloads.push(
            toPayload(v, user?.nickname || undefined, i === 0 && variants.length > 1 ? "有变体" : "无变体", parent),
          ),
        );
      }
    });
    // 选品审批联动：selection_id 只挂到第一条新品（审批只执行一次）
    if (selectionId && payloads.length > 0) payloads[0].selection_id = Number(selectionId);
    setSaving(true);
    try {
      if (payloads.length > 1) await developmentBotApi.createBatch(payloads);
      else {
        const res = await developmentBotApi.create(payloads[0]);
        if (selectionId && res.data?.data?.selection_approved === false) {
          message.info("新品已保存；关联选品此前已审批通过，未重复创建产品与补货单");
          navigate("/development");
          return;
        }
      }
      if (selectionId) {
        message.success("新品已保存，关联选品已审批通过，产品与补货单已自动创建");
        navigate("/product-selection");
      } else {
        message.success(`已提交 ${payloads.length} 条新品到数据库；如填写了店铺采购数量，已自动生成补货单可在进销存-补货管理中查看；已按部门推送采购/仓库/美工提醒`);
        navigate("/development");
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setSaving(false);
    }
  };

  // ============ 仓库回填模式（KPI 通知跳转） ============
  if (warehouseRecordId) {
    return (
      <div style={{ height: "100%", overflowY: "auto", background: "#f5f7fb" }}>
      <ConfigProvider theme={{ token: { fontSize: 15 } }}>
      <div style={{ padding: "24px 32px 40px", maxWidth: 1200, margin: "0 auto", fontSize: 15 }}>
          <Space direction="vertical" size={4} style={{ marginBottom: 20 }}>
            <Button type="link" icon={<ArrowLeft size={16} />} onClick={() => navigate("/development")} style={{ padding: 0 }}>返回新品记录</Button>
            <Title level={2} style={{ margin: 0 }}>上传六面图、尺寸图、平铺图与仓库备注</Title>
            <Text type="secondary">六面图须上传满 6 张，尺寸图、平铺图须至少上传 1 张，齐全后方可保存。</Text>
          </Space>
          {warehouseLoading ? (
            <Card bordered={false}><div style={{ display: "flex", justifyContent: "center", padding: 40 }}><Spin /></div></Card>
          ) : warehouseNotFound || !warehouseRecord ? (
            <Card bordered={false}><Result status="warning" title="未找到对应新品记录" subTitle="记录可能已删除或无权查看" extra={<Button type="primary" onClick={() => navigate("/development")}>返回列表</Button>} /></Card>
          ) : (
            <Card bordered={false}>
              <Descriptions column={2} size="small" style={{ marginBottom: 20 }}>
                <Descriptions.Item label="产品编码">{warehouseRecord.product_code || "-"}</Descriptions.Item>
                <Descriptions.Item label="产品中文名称">{warehouseRecord.product_name_zh || "-"}</Descriptions.Item>
                <Descriptions.Item label="英文标题" span={2}>{warehouseRecord.title || "-"}</Descriptions.Item>
                <Descriptions.Item label="类目">{warehouseRecord.category || "-"}</Descriptions.Item>
                <Descriptions.Item label="开发人员">{warehouseRecord.developer || "-"}</Descriptions.Item>
              </Descriptions>
              <Form.Item label="六面图（必传6张）" required style={{ marginBottom: 20 }}>
                <ImagesUpload maxCount={6} placeholder="上传六面图" value={sixFaceImages} onChange={setSixFaceImages} />
              </Form.Item>
              <Form.Item label="尺寸图（必传）" required style={{ marginBottom: 20 }}>
                <Text type="secondary" style={{ display: "block", marginBottom: 8 }}>
                  需将尺子比量产品进行拍摄，并保证画面清晰、可看清尺子刻度。
                </Text>
                <ImagesUpload maxCount={0} placeholder="上传尺寸图" value={sizeImages} onChange={setSizeImages} />
              </Form.Item>
              <Form.Item label="平铺图（必传）" required style={{ marginBottom: 20 }}>
                <Text type="secondary" style={{ display: "block", marginBottom: 8 }}>
                  请尽量拍摄清晰。
                </Text>
                <ImagesUpload maxCount={0} placeholder="上传平铺图" value={flatImages} onChange={setFlatImages} />
              </Form.Item>
              <Form.Item label="仓库备注" style={{ marginBottom: 24 }}>
                <Input.TextArea rows={3} value={warehouseNote} onChange={(e) => setWarehouseNote(e.target.value)} placeholder="填写仓库备注" />
              </Form.Item>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                <Button onClick={() => navigate("/development")}>取消</Button>
                <Button type="primary" icon={<Save size={16} />} loading={saving} onClick={handleWarehouseSave}>保存</Button>
              </div>
            </Card>
          )}
        </div>
      </ConfigProvider>
      </div>
    );
  }

  // ============ 编辑商品信息模式：复用添加新品整页表单（单条记录） ============
  if (editRecordId && (editLoading || editNotFound || !editInitialRow)) {
    return (
      <div style={{ height: "100%", overflowY: "auto", background: "#f5f7fb" }}>
        <div style={{ padding: "24px 32px 40px", maxWidth: 1200, margin: "0 auto" }}>
          <Button type="link" icon={<ArrowLeft size={16} />} onClick={() => navigate("/development")} style={{ padding: 0 }}>返回新品记录</Button>
          <Card bordered={false} style={{ marginTop: 12 }}>
            {editNotFound ? (
              <Result status="warning" title="未找到对应新品记录" subTitle="记录可能已删除或无权查看" extra={<Button type="primary" onClick={() => navigate("/development")}>返回列表</Button>} />
            ) : (
              <div style={{ display: "flex", justifyContent: "center", padding: 40 }}><Spin tip="正在加载商品信息…" /></div>
            )}
          </Card>
        </div>
      </div>
    );
  }

  const isEditMode = !!editRecordId && !!editInitialRow;

  // ============ 批量添加新品模式 ============
  return (
    <ConfigProvider theme={{ token: { fontSize: 15 } }}>
    <div style={{ height: "100%", overflowY: "auto", background: "#f5f7fb" }}>
      <div style={{ padding: "24px 32px 40px", maxWidth: 1800, margin: "0 auto", fontSize: 15 }}>
        <Space direction="vertical" size={4} style={{ marginBottom: 20 }}>
          <Button type="link" icon={<ArrowLeft size={16} />} onClick={() => navigate("/development")} style={{ padding: 0 }}>返回新品记录</Button>
          <Title level={2} style={{ margin: 0 }}>{isEditMode ? "编辑商品信息" : "批量添加新品"}</Title>
          {isEditMode && editOrigin && (
            <Alert
              type="info"
              showIcon
              style={{ marginTop: 8 }}
              message={
                <Space size={8} wrap>
                  <span>正在编辑记录 <b>{editOrigin.record_id}</b>{editOrigin.product_code ? `（产品编码 ${editOrigin.product_code}）` : ""}</span>
                  <Tag color="blue">{editOrigin.has_variant || "无变体"}</Tag>
                  {editOrigin.product_name_zh && <span>{editOrigin.product_name_zh}</span>}
                </Space>
              }
              description="表单内容与「添加新品」页完全一致；保存后更新该条开发记录，并按当前店铺站点刷新产品管理平台信息的翻译回传。变体是独立记录，如需修改变体请在列表中编辑对应变体记录。"
            />
          )}
          {selectionId && selectionInfo && (
            <Alert
              type="info"
              showIcon
              style={{ marginTop: 8 }}
              message={`正在为选品「${selectionInfo.asin || selectionInfo.product_title || `#${selectionId}`}」创建新品，已带出申请信息；保存后将自动创建产品与补货单，并把选品标记为已审批`}
            />
          )}
          {!isEditMode && (
            <Text type="secondary">填写新品内容后点卡片右上角「添加变体」，当前内容会直接转为标题下方的「变体 1」，继续添加则自动复制变体 1；保存后各新品与变体均写入产品开发数据库（ad_product_info），并按部门推送采购/仓库/美工提醒。</Text>
          )}
        </Space>

        <Form form={form} layout="vertical" scrollToFirstError={{ behavior: "smooth", block: "center" }} onFinish={isEditMode ? handleEditSubmit : handleSubmit} onFinishFailed={() => setCollapsedVariants({})} initialValues={isEditMode ? { products: [editInitialRow] } : { products: [emptyRow()] }}>
          <Form.List name="products">
            {(fields, { add, remove }) => (
              <>
                {!isEditMode && (
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
                  <Space><Tag color="blue">批量录入</Tag><Text type="secondary">共 {fields.length} 条新品</Text></Space>
                  <Space>
                    <Button icon={<FileSpreadsheet size={16} />} onClick={() => { setImportResult(null); setImportOpen(true); }}>导入模板</Button>
                    <Button type="primary" icon={<Plus size={16} />} onClick={() => add(emptyRow())}>新增一行</Button>
                  </Space>
                </div>
                )}
                {fields.map((field, index) => (
                  <Card
                    key={field.key}
                    size="small"
                    bordered={false}
                    title={<ProductCardTitle form={form} name={field.name} index={index} />}
                    extra={
                      isEditMode ? <Tag color="geekblue" style={{ marginInlineEnd: 4 }}>单条编辑</Tag> : (
                      <Space>
                        <Button
                          type="text"
                          icon={<CopyPlus size={16} />}
                          onClick={() => {
                            const row: any = form.getFieldValue(["products", field.name]);
                            if (!row) return;
                            add(cloneProductRow(row), field.name + 1);
                            message.success("已复制当前新品内容到新行");
                          }}
                        >
                          复制内容
                        </Button>
                        <Button
                          type="text"
                          icon={<PlusCircle size={16} />}
                          onClick={() => {
                            const parent: any = form.getFieldValue(["products", field.name]) || {};
                            const variants = form.getFieldValue(["products", field.name, "variants"]);
                            const list = Array.isArray(variants) ? variants : [];
                            // 首次添加：把新品主表单当前已填内容整体转为变体 1（主表单随之收起）；
                            // 之后再添加：直接深拷贝变体 1，避免重复填写。
                            let newVariant: any;
                            if (list.length > 0) {
                              // 后续变体深拷贝变体 1（颜色等内容原样复制，允许不同变体同色，不再追加数字）
                              newVariant = cloneRow(list[0]);
                            } else {
                              newVariant = cloneRow(parent);
                              delete newVariant.variants;
                            }
                            const next = [...list, newVariant];
                            form.setFieldValue(["products", field.name, "variants"], next);
                            message.success(list.length === 0 ? "当前填写内容已转为变体 1" : `已复制变体 1，新增变体 ${next.length}`);
                          }}
                        >
                          添加变体
                        </Button>
                        <Button type="text" danger icon={<MinusCircle size={17} />} onClick={() => fields.length > 1 ? remove(field.name) : message.warning("至少保留一条新品记录")}>删除</Button>
                      </Space>
                      )
                    }
                    style={{ marginBottom: 16 }}
                    bodyStyle={{ display: "flex", flexDirection: "column" }}
                  >
                    <ParentProductFields form={form} name={field.name} sellingSymbol={isEditMode ? editSellingSymbol : undefined} />
                    <div style={{ order: 1 }}>
                    <Form.List name={[field.name, "variants"]}>
                      {(variantFields, { remove: removeVariant }) => {
                        if (variantFields.length === 0) return null;
                        const variantKeys = variantFields.map((vf) => `${field.key}-${vf.key}`);
                        const allCollapsed = variantKeys.every((k) => !!collapsedVariants[k]);
                        return (
                          <div>
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
                              <Text strong>变体（{variantFields.length} 个）</Text>
                              <Button
                                type="link"
                                size="small"
                                onClick={() =>
                                  setCollapsedVariants((prev) => {
                                    const next = { ...prev };
                                    variantKeys.forEach((k) => { next[k] = !allCollapsed; });
                                    return next;
                                  })
                                }
                              >
                                {allCollapsed ? "展开全部" : "折叠全部"}
                              </Button>
                            </div>
                            {variantFields.map((vf, vIndex) => {
                              const collapseKey = `${field.key}-${vf.key}`;
                              const collapsed = !!collapsedVariants[collapseKey];
                              return (
                                <div
                                  key={vf.key}
                                  style={{
                                    border: "1px solid #dbeafe",
                                    borderRadius: 8,
                                    marginBottom: 12,
                                    background: "#f8fbff",
                                    overflow: "hidden",
                                  }}
                                >
                                  <div
                                    style={{
                                      display: "flex",
                                      alignItems: "center",
                                      justifyContent: "space-between",
                                      padding: "8px 12px",
                                      cursor: "pointer",
                                      background: "#eff6ff",
                                      borderBottom: collapsed ? "none" : "1px solid #dbeafe",
                                    }}
                                    onClick={() =>
                                      setCollapsedVariants((prev) => ({ ...prev, [collapseKey]: !prev[collapseKey] }))
                                    }
                                  >
                                    <Space>
                                      {collapsed ? (
                                        <ChevronRight size={16} color="#1677ff" />
                                      ) : (
                                        <ChevronDown size={16} color="#1677ff" />
                                      )}
                                      <span style={{ color: "#1677ff", fontWeight: 600 }}>变体 {vIndex + 1}</span>
                                      <VariantNameWatcher form={form} path={["products", field.name, "variants", vf.name]} />
                                    </Space>
                                    <Button
                                      type="text"
                                      danger
                                      size="small"
                                      icon={<MinusCircle size={15} />}
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        const current = form.getFieldValue(["products", field.name, "variants"]);
                                        const vList = Array.isArray(current) ? current : [];
                                        if (vList.length <= 1) {
                                          // 删除最后一个变体：把其当前内容恢复回新品主表单，回到普通新品录入模式
                                          const restored = cloneRow(vList[0] || {});
                                          delete restored.variants;
                                          form.setFieldValue(
                                            ["products", field.name],
                                            { ...emptyVariant(), ...restored, variants: [] },
                                          );
                                          setCollapsedVariants((prev) => {
                                            const nextState = { ...prev };
                                            const prefix = `${field.key}-`;
                                            Object.keys(nextState).forEach((k) => {
                                              if (k.startsWith(prefix)) delete nextState[k];
                                            });
                                            return nextState;
                                          });
                                          message.info("已删除变体，内容恢复到新品表单");
                                        } else {
                                          removeVariant(vf.name);
                                        }
                                      }}
                                    >
                                      删除变体
                                    </Button>
                                  </div>
                                  <div style={{ padding: collapsed ? 0 : "12px 14px 4px", display: collapsed ? "none" : "block" }}>
                                    <ProductFields
                                      form={form}
                                      namePath={[vf.name]}
                                      rootPath={["products", field.name, "variants", vf.name]}
                                    />
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        );
                      }}
                    </Form.List>
                    </div>
                  </Card>
                ))}
              </>
            )}
          </Form.List>
          <Modal
            open={importOpen}
            title="导入新品模板"
            footer={null}
            width={560}
            onCancel={() => setImportOpen(false)}
          >
            <Space direction="vertical" size={14} style={{ width: "100%" }}>
              <Button type="primary" icon={<Download size={16} />} onClick={handleDownloadTemplate}>
                下载导入新品模板
              </Button>
              <Text type="secondary" style={{ fontSize: 12 }}>
                模板中类目、季节性、紧急度、关联店铺列已带下拉选项；一行一条新品。关联店铺支持「分组×数量」多组（顿号分隔，如 美东×100、美西×50）；采购链接/采购信息可填多行，按行一一对应成组。上传解析后填入下方表单，检查编辑再保存发布（不会直接入库）。
              </Text>
              <Upload.Dragger
                accept=".xlsx"
                maxCount={1}
                showUploadList={false}
                disabled={importing}
                beforeUpload={(file) => { handleImportFile(file); return false; }}
              >
                <div style={{ padding: "18px 0" }}>
                  {importing ? <Spin /> : <FileSpreadsheet size={34} color="#1677ff" />}
                  <div style={{ marginTop: 8, fontWeight: 600 }}>点击或拖入填写好的模板文件</div>
                  <Text type="secondary" style={{ fontSize: 12 }}>仅支持 .xlsx 格式</Text>
                </div>
              </Upload.Dragger>
              {importResult && (
                <div>
                  {importResult.created > 0 && (
                    <Alert
                      type="success"
                      showIcon
                      message={`成功导入 ${importResult.created} 条新品`}
                      style={{ marginBottom: 8 }}
                    />
                  )}
                  {importResult.errors.length > 0 && (
                    <Alert
                      type="error"
                      showIcon
                      message={`检测到 ${importResult.errors.length} 行数据异常，未导入`}
                      description={
                        <div style={{ marginTop: 6 }}>
                          <div style={{ fontWeight: 600, marginBottom: 6, fontSize: 13 }}>异常汇总（请修正模板中对应行后重新上传）：</div>
                          <div style={{ maxHeight: 220, overflowY: "auto", border: "1px solid #fecaca", borderRadius: 6, background: "#fef2f2", padding: "6px 12px" }}>
                            {importResult.errors.map((e, i) => (
                              <div key={i} style={{ fontSize: 12, color: "#b91c1c", lineHeight: 2, borderBottom: i < importResult.errors.length - 1 ? "1px dashed #fecaca" : "none" }}>
                                <Tag color="red" style={{ marginRight: 8 }}>第 {e.row} 行</Tag>
                                {e.msg}
                              </div>
                            ))}
                          </div>
                        </div>
                      }
                    />
                  )}
                  {importResult.created === 0 && importResult.errors.length === 0 && (
                    <Alert type="warning" showIcon message="没有导入任何记录，请检查模板内容（空行不会导入）" />
                  )}
                </div>
              )}
            </Space>
          </Modal>

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
            <Button onClick={() => navigate("/development")}>{isEditMode ? "返回" : "取消"}</Button>
            <Button type="primary" htmlType="submit" icon={<Save size={16} />} loading={saving}>{isEditMode ? "保存修改" : "保存批量新品"}</Button>
          </div>
        </Form>
      </div>
    </div>
    </ConfigProvider>
  );
};

export default ProductDevelopmentCreate;
