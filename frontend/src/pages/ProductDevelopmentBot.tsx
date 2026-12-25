import React, { useMemo, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Col,
  DatePicker,
  Descriptions,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Pagination,
  Popconfirm,
  Popover,
  Progress,
  Row,
  Select,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
  message,
} from "antd";
import {
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  FileText,
  ImageOff,
  ImagePlus,
  Info,
  MinusCircle,
  Pencil,
  Plus,
  PlusCircle,
  RefreshCw,
  Rocket,
  RotateCcw,
  Search,
  ShoppingCart,
  Trash2,
  Warehouse,
} from "lucide-react";
import { useNavigate, useSearchParams } from "react-router-dom";
import dayjs from "dayjs";
import {
  departmentsApi,
  developmentBotApi,
  listingGenerationApi,
  type DevelopmentProject,
  type DevMyRoles,
  type LingxingImportJob,
  type LingxingImportPreview,
  type LingxingImportResult,
  type ProductDevelopmentPayload,
  type ProjectDocInfo,
} from "../api";
import { useAuth } from "../contexts/AuthContext";
import ImagesUpload from "../components/ImagesUpload";
import StoreGroupPicker, { HAS_VARIANT_OPTIONS } from "../components/StoreGroupPicker";

const { Title, Text } = Typography;
const PAGE_SIZE = 10;

// 卡片操作栏图标按钮统一样式
const CardOpBtnStyle = () => (
  <style>{`
    .card-op-btn { width: 34px; height: 30px; display: inline-flex; align-items: center; justify-content: center; color: #475569; }
    .card-op-btn:hover { color: #1677ff !important; background: #eff6ff !important; }
    .card-op-btn.ant-btn-dangerous, .card-op-btn.ant-btn-dangerous:hover { color: #ef4444; }
  `}</style>
);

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

// 状态筛选（与 KPI 卡片联动：?tab=purchase|six_face|designer|review）
const STATUS_FILTER_OPTIONS = [
  { label: "待填采购单价", value: "purchase" },
  { label: "未上传", value: "six_face" },
  { label: "仓库已上传图片", value: "six_face_uploaded" },
  { label: "待上传产品图", value: "designer" },
  { label: "待审核产品图", value: "review" },
  { label: "美工未通过", value: "review_rejected" },
  { label: "图片已审核", value: "reviewed" },
  { label: "待生成采购单", value: "not_ordered" },
  { label: "产品已采购", value: "purchased" },
];

// 信息缺失筛选：下拉选择缺失字段，筛选出该字段为空的商品
const MISSING_FIELD_OPTIONS = [
  { label: "英文标题", value: "title" },
  { label: "产品中文名", value: "product_name_zh" },
  { label: "商品类目", value: "category" },
  { label: "关键词", value: "keywords" },
  { label: "采购单价", value: "purchase_price" },
  { label: "关联店铺", value: "related_store" },
  { label: "采购链接", value: "purchase_links" },
  { label: "采购图片/信息分组", value: "purchase_items" },
  { label: "仓库备注", value: "warehouse_note" },
  { label: "站点负责人", value: "site_owners" },
  { label: "竞品ASIN", value: "competitors" },
  { label: "德语关键词", value: "de_keywords" },
  { label: "英语关键词", value: "en_keywords" },
  { label: "澳洲关键词", value: "au_keywords" },
];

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

interface EmployeeItem {
  nickname?: string | null;
  username?: string;
  department_names?: string;
}

const purchasedTagColor = (value?: string | null) => {
  if (value === "已采购") return "green";
  if (value === "已生成采购单") return "blue";
  return "orange";
};

const getValidImageUrl = (images: string[]) => images.find((image) => /^(https?:\/\/|\/)/i.test(image));

const ProductVisual: React.FC<{ images: string[]; unapprovedWithImages?: boolean }> = ({ images, unapprovedWithImages }) => {
  const [failed, setFailed] = useState(false);
  const imageUrl = getValidImageUrl(images);
  const showImage = Boolean(imageUrl) && !failed;

  return (
    <div style={{ height: 190, background: "#f1f5f9", position: "relative", overflow: "hidden" }}>
      {showImage ? (
        <img src={imageUrl} alt="新品美工图" onError={() => setFailed(true)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
      ) : (
        <div style={{ height: "100%", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 8, color: "#94a3b8" }}>
          <ImageOff size={34} strokeWidth={1.5} />
          <Text type="secondary">{unapprovedWithImages ? "美工图片暂未通过" : images.length ? "图片待上传" : "暂无美工图片"}</Text>
        </div>
      )}
      {images.length > 1 && <Tag style={{ position: "absolute", right: 12, bottom: 12, margin: 0 }}>{images.length} 张</Tag>}
    </div>
  );
};

const urgencyTagColor = (value?: string | null) => {
  if (value === "十分紧急" || value === "高") return "red";
  if (value === "中") return "orange";
  return "default";
};

// TOS 图片命名规范：新品_中文名_日期_序号（清洗文件名非法字符，日期 YYYYMMDD）
const sanitizeFileNamePart = (s?: string | null) =>
  (s || "").trim().replace(/[\\/:*?"<>|\s,，;；]/g, "").slice(0, 40) || "未命名";

const buildDevImageName = (nameZh: string | null | undefined, dateStr: string | null | undefined, index: number) => {
  const d = (dateStr || "").replace(/-/g, "").slice(0, 8) || dayjs().format("YYYYMMDD");
  return `新品_${sanitizeFileNamePart(nameZh)}_${d}_${index + 1}`;
};

// 详情弹窗图片：加载失败时显示失败原因占位、重试与查看原图，不再静默隐藏
const SafeImage: React.FC<{ src: string; alt: string }> = ({ src, alt }) => {
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  if (failed) {
    return (
      <div style={{ width: "100%", height: 120, borderRadius: 6, background: "#fff1f2", border: "1px solid #fecdd3", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 6, fontSize: 12, color: "#be123c", padding: 6, textAlign: "center" }}>
        <span>图片加载失败</span>
        <div style={{ display: "flex", gap: 6 }}>
          <Button size="small" onClick={() => { setFailed(false); setRetry((r) => r + 1); }}>重试</Button>
          <Button size="small" type="link" href={src} target="_blank">查看原图</Button>
        </div>
      </div>
    );
  }
  const sep = src.includes("?") ? "&" : "?";
  return (
    <img src={retry ? `${src}${sep}_retry=${retry}` : src} alt={alt} loading="lazy"
      style={{ width: "100%", height: 120, objectFit: "cover", borderRadius: 6, background: "#f8fafc" }}
      onError={() => setFailed(true)} />
  );
};

// 详情弹窗分区标题
const DetailSection: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div style={{ marginTop: 18 }}>
    <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 10, color: "#1e293b", display: "flex", alignItems: "center", gap: 8 }}>
      <span style={{ width: 3, height: 14, background: "#1677ff", borderRadius: 2, display: "inline-block" }} />
      {title}
    </div>
    {children}
  </div>
);

// 飞书文档/采购详情按钮：点击弹窗分三段展示（文档链接/采购图片/采购信息）；无文档链接时按记录字段显示
const DocButton: React.FC<{ record: DevelopmentProject; canViewPurchase: boolean }> = ({ record, canViewPurchase }) => {
  const [open, setOpen] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [doc, setDoc] = useState<ProjectDocInfo | null>(null);

  const hasDocLink = Boolean(record.doc_link);

  const loadDoc = async () => {
    if (!hasDocLink) return;
    setLoading(true);
    try {
      const res = await developmentBotApi.getDoc(record.record_id);
      setDoc(res.data?.data || null);
    } catch (e: any) {
      setDoc({ message: e?.response?.data?.detail || "文档加载失败" });
    } finally {
      setLoaded(true);
      setLoading(false);
    }
  };

  const handleOpenChange = (next: boolean) => {
    setOpen(next);
    if (next && !loaded && !loading) loadDoc();
  };

  const handleOpenModal = () => {
    setModalOpen(true);
    setOpen(false);
    if (!loaded && !loading) loadDoc();
  };

  const docTitle = record.doc_name || (hasDocLink ? "飞书文档" : "采购详情");

  // 文档模式数据
  const docImages = (doc?.elements || []).filter((el) => el.type === "image" && el.file_token);
  const docText = (doc?.elements || [])
    .filter((el) => el.type !== "image" && el.content)
    .map((el) => el.content)
    .join("\n");
  // 记录字段模式数据（文档链接为空时）
  const recordLinks = record.purchase_links || [];
  const recordImages = (record.purchase_images || []).filter((u) => /^(https?:\/\/|\/)/i.test(u));

  const Section: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
    <div style={{ marginBottom: 14, minWidth: 0 }}>
      <Text strong style={{ display: "block", marginBottom: 6, fontSize: 13, color: "#1e293b" }}>{label}</Text>
      {children}
    </div>
  );

  const linkStyle: React.CSSProperties = { display: "block", color: "#1677ff", wordBreak: "break-all", fontSize: 13, lineHeight: 1.8 };

  const renderSections = (compact: boolean) => {
    if (loading && hasDocLink) {
      return <div style={{ display: "flex", justifyContent: "center", padding: 24 }}><Spin /></div>;
    }
    if (!hasDocLink) {
      // 文档链接为空：按新品填写的采购链接/采购图片/采购信息字段显示（仅采购部与管理员可见）
      if (!canViewPurchase) {
        return <Text type="secondary" style={{ fontSize: 13 }}>采购信息仅采购部与管理员可见</Text>;
      }
      return (
        <>
          <Section label="采购链接">
            {recordLinks.length > 0 ? (
              recordLinks.map((l, i) => (
                <a key={i} href={l} target="_blank" rel="noreferrer" style={linkStyle}>{l}</a>
              ))
            ) : (
              <Text type="secondary" style={{ fontSize: 13 }}>暂无</Text>
            )}
          </Section>
          <Section label="采购图片">
            {recordImages.length > 0 ? (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(90px, 1fr))", gap: 8 }}>
                {recordImages.map((u, i) => (
                  <img key={i} src={u} alt={`采购图${i + 1}`} loading="lazy"
                    style={{ width: "100%", height: 90, objectFit: "cover", borderRadius: 4, background: "#f8fafc" }}
                    onError={(e) => { e.currentTarget.style.visibility = "hidden"; }} />
                ))}
              </div>
            ) : (
              <Text type="secondary" style={{ fontSize: 13 }}>暂无</Text>
            )}
          </Section>
          <Section label="采购信息">
            {record.purchase_info ? (
              <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word", fontSize: 13, lineHeight: 1.8, color: "#334155" }}>{record.purchase_info}</div>
            ) : (
              <Text type="secondary" style={{ fontSize: 13 }}>暂无</Text>
            )}
          </Section>
        </>
      );
    }
    // 文档模式：文档链接 + 文档内图片 + 文档文字
    return (
      <>
        {doc?.links_hidden ? (
          <div style={{ marginBottom: 10, padding: "4px 10px", borderRadius: 4, background: "#fff7e6", border: "1px solid #ffd591", color: "#d46b08", fontSize: 12 }}>
            文档中含 {doc.links_hidden} 个采购链接，仅采购部可见
          </div>
        ) : null}
        <Section label="文档链接">
          {doc?.doc_link ? (
            <a href={doc.doc_link} target="_blank" rel="noreferrer" style={linkStyle}>{doc.doc_link}</a>
          ) : (
            <Text type="secondary" style={{ fontSize: 13 }}>暂无</Text>
          )}
        </Section>
        <Section label="采购图片">
          {docImages.length > 0 ? (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(110px, 1fr))", gap: 8, maxHeight: compact ? 260 : 380, overflowY: "auto" }}>
              {docImages.map((el, i) => (
                <img key={i} src={`/api/product-development/doc-image/${el.file_token}`} alt={`文档图${i + 1}`} loading="lazy"
                  style={{ width: "100%", height: 110, objectFit: "cover", borderRadius: 4, background: "#f8fafc" }}
                  onError={(e) => { e.currentTarget.style.visibility = "hidden"; }} />
              ))}
            </div>
          ) : (
            <Text type="secondary" style={{ fontSize: 13 }}>暂无</Text>
          )}
        </Section>
        <Section label="采购信息">
          {docText || doc?.content ? (
            <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word", fontSize: 13, lineHeight: 1.8, color: "#334155", maxHeight: compact ? 200 : 320, overflowY: "auto" }}>
              {docText || doc?.content}
            </div>
          ) : (
            <Text type="secondary" style={{ fontSize: 13 }}>{doc?.message || "暂无"}</Text>
          )}
        </Section>
      </>
    );
  };

  return (
    <>
      <Popover
        open={open}
        onOpenChange={handleOpenChange}
        trigger="hover"
        mouseEnterDelay={0.35}
        title={
          <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <FileText size={14} /> {docTitle}
          </span>
        }
        content={<div style={{ width: 420, maxWidth: "70vw", overflow: "hidden" }}>{renderSections(true)}</div>}
      >
        <Tooltip title={docTitle}>
          <Button type="text" icon={<FileText size={15} />} onClick={handleOpenModal} />
        </Tooltip>
      </Popover>
      <Modal
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        footer={null}
        width={880}
        title={
          <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <FileText size={16} /> {docTitle}
            {doc?.doc_link && (
              <Button
                type="link"
                size="small"
                icon={<ExternalLink size={13} />}
                onClick={(e) => { e.stopPropagation(); window.open(doc.doc_link!, "_blank"); }}
              >
                在飞书中打开
              </Button>
            )}
          </span>
        }
      >
        <div style={{ overflow: "hidden" }}>{renderSections(false)}</div>
      </Modal>
    </>
  );
};

const ProductDevelopmentBot: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [items, setItems] = useState<DevelopmentProject[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(PAGE_SIZE);
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(false);
  const [employees, setEmployees] = useState<EmployeeItem[]>([]);
  const [roles, setRoles] = useState<DevMyRoles | null>(null);

  // 自定义类目（管理员可添加）
  const [customCategories, setCustomCategories] = useState<string[]>([]);
  const [categoryModalOpen, setCategoryModalOpen] = useState(false);
  const [categoryName, setCategoryName] = useState("");
  const [categorySaving, setCategorySaving] = useState(false);

  const categorySelectOptions = useMemo(
    () => [
      ...Array.from(new Set([...customCategories])).map((c) => ({ label: c, value: c })),
      ...(roles?.is_admin ? [{ label: "＋ 新增类目", value: "__add_category__" }] : []),
    ],
    [customCategories, roles?.is_admin],
  );

  const loadCustomCategories = () => {
    developmentBotApi
      .getCategories()
      .then((res) => setCustomCategories(res.data?.data || []))
      .catch(() => {});
  };

  const handleAddCategory = async () => {
    const name = categoryName.trim();
    if (!name) {
      message.warning("请输入类目名称");
      return;
    }
    setCategorySaving(true);
    try {
      await developmentBotApi.addCategory(name);
      message.success(`类目「${name}」已添加`);
      loadCustomCategories();
      setCategoryFilter(name);
      setPage(1);
      setCategoryModalOpen(false);
      setCategoryName("");
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "添加失败，请稍后重试");
    } finally {
      setCategorySaving(false);
    }
  };


  // 勾选生成补货单
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [replenishOpen, setReplenishOpen] = useState(false);
  const [replenishNotes, setReplenishNotes] = useState("");
  const [replenishSaving, setReplenishSaving] = useState(false);

  // 四类部门协作弹窗
  const [purchaseRecord, setPurchaseRecord] = useState<DevelopmentProject | null>(null);
  const [purchaseForm] = Form.useForm();
  const [purchaseSaving, setPurchaseSaving] = useState(false);
  const [warehouseRecord, setWarehouseRecord] = useState<DevelopmentProject | null>(null);
  const [warehouseImages, setWarehouseImages] = useState<string[]>([]);
  const [warehouseSizeImages, setWarehouseSizeImages] = useState<string[]>([]);
  const [warehouseFlatImages, setWarehouseFlatImages] = useState<string[]>([]);
  const [warehouseNote, setWarehouseNote] = useState("");
  const [warehouseSaving, setWarehouseSaving] = useState(false);
  const openWarehouseModal = (item: DevelopmentProject) => {
    setWarehouseImages(item.six_face_images || []);
    setWarehouseSizeImages(item.size_images || []);
    setWarehouseFlatImages(item.flat_images || []);
    setWarehouseNote(item.warehouse_note || "");
    setWarehouseRecord(item);
  };
  const [designerRecord, setDesignerRecord] = useState<DevelopmentProject | null>(null);
  const [designerImages, setDesignerImages] = useState<string[]>([]);
  const [designerSaving, setDesignerSaving] = useState(false);
  const [reviewRecord, setReviewRecord] = useState<DevelopmentProject | null>(null);
  const [detailRecord, setDetailRecord] = useState<DevelopmentProject | null>(null);
  // 采购信息可见性：仅采购部门与管理员（查看详情里的采购单价/链接/图片/信息/备注）
  const canViewPurchase = !!(roles?.can_purchase || roles?.is_admin);
  const [reviewSaving, setReviewSaving] = useState(false);

  const [editing, setEditing] = useState<DevelopmentProject | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [editForm] = Form.useForm();
  const [copyingId, setCopyingId] = useState<string | null>(null);
  const [listingGenerating, setListingGenerating] = useState(false);
  const { user } = useAuth();

  // 详情弹窗：重新调用 Listing 生成接口并保存到当前新品记录
  const regenerateDetailListing = async () => {
    if (!detailRecord || listingGenerating) return;
    const rec: any = detailRecord;
    const title = String(rec.title || "").trim();
    const keywords = String(rec.keywords || "").trim();
    const category = String(rec.category || "").trim();
    const seasonality = String(rec.seasonality || "").trim();
    if (!title || !keywords || !category || !seasonality) {
      message.warning("该新品缺少英文标题 / 关键词 / 类目 / 产品季节性，无法生成 Listing");
      return;
    }
    setListingGenerating(true);
    try {
      const resp = await listingGenerationApi.generateFromInfo({
        title,
        keywords,
        category,
        seasonality,
        competitors: String(rec.competitors || "").trim(),
        site: "US",
      });
      if (!resp.data?.success) throw new Error(resp.data?.message || "Listing 生成失败");
      const d: any = resp.data.data || {};
      const bullets = Array.isArray(d.bullet_points) ? d.bullet_points.join("\n") : String(d.bullet_points || "");
      const patch = {
        listing_title: title,
        listing_highlights: d.item_highlights || "",
        listing_bullets: bullets,
        listing_description: d.product_description || "",
        listing_search_terms: d.search_terms || keywords,
        listing_updated_at: dayjs().format("YYYY-MM-DD HH:mm:ss"),
      };
      await developmentBotApi.update(rec.record_id, patch as any);
      setDetailRecord({ ...(detailRecord as any), ...patch });
      message.success("Listing 已重新生成并保存");
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.response?.data?.message || e?.message || "Listing 生成失败");
    } finally {
      setListingGenerating(false);
    }
  };

  // 店铺选择统一使用 StoreGroupPicker（内部自行拉取店铺/分组数据）。
  // 注意：历史 store_quantities 中可能存的是店铺分组名（组级数量），编辑回填时保持原值，
  // 由 StoreGroupPicker 归入「已选历史项」展示，避免自动展开成组内每个店铺导致数量倍增。

  // 筛选栏状态（与选品机器人筛选栏一致）
  const [categoryFilter, setCategoryFilter] = useState<string>();
  const [urgencyFilter, setUrgencyFilter] = useState<string>();
  const [seasonalityFilter, setSeasonalityFilter] = useState<string>();
  const [developerFilter, setDeveloperFilter] = useState<string>();
  const [dateFilter, setDateFilter] = useState<[dayjs.Dayjs | null, dayjs.Dayjs | null] | null>(null);
  const [statusFilter, setStatusFilter] = useState<string[]>();
  const [missingFilter, setMissingFilter] = useState<string[]>();
  const [filterOptions, setFilterOptions] = useState<{
    categories: string[];
    urgencies: string[];
    seasonalities: string[];
    developers: string[];
  }>({ categories: [], urgencies: [], seasonalities: [], developers: [] });

  // 筛选下拉选项（取自数据库去重）+ 当前用户角色
  React.useEffect(() => {
    developmentBotApi
      .getFilters()
      .then((res) => {
        if (res.data?.success) setFilterOptions(res.data.data || { categories: [], urgencies: [], seasonalities: [], developers: [] });
      })
      .catch(() => {});
    developmentBotApi
      .getMyRoles()
      .then((res) => {
        if (res.data?.success) setRoles(res.data.data);
      })
      .catch(() => {});
    loadCustomCategories();
  }, []);

  // 数据加载
  const fetchData = React.useCallback(async (targetPage = page, targetSearch = search) => {
    setLoading(true);
    try {
      const res = await developmentBotApi.list({
        page: targetPage,
        page_size: pageSize,
        search: targetSearch || undefined,
        category: categoryFilter,
        urgency: urgencyFilter,
        seasonality: seasonalityFilter,
        developer: developerFilter,
        date_start: dateFilter?.[0] ? dateFilter[0].format("YYYY-MM-DD") : undefined,
        date_end: dateFilter?.[1] ? dateFilter[1].format("YYYY-MM-DD") : undefined,
        status: statusFilter && statusFilter.length ? statusFilter.join(",") : undefined,
        missing: missingFilter && missingFilter.length ? missingFilter.join(",") : undefined,
      });
      if (res.data?.success) {
        setItems(res.data.data?.items || []);
        setTotal(res.data.data?.total || 0);
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "加载新品记录失败");
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, pageSize, search, categoryFilter, urgencyFilter, seasonalityFilter, developerFilter, dateFilter, statusFilter, missingFilter]);

  React.useEffect(() => {
    fetchData(page, search);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, pageSize, search, categoryFilter, urgencyFilter, seasonalityFilter, developerFilter, dateFilter, statusFilter, missingFilter]);

  // 搜索防抖
  React.useEffect(() => {
    const timer = setTimeout(() => {
      setPage(1);
      setSearch(searchInput.trim());
    }, 400);
    return () => clearTimeout(timer);
  }, [searchInput]);

  // 员工列表（按部门分组）；非管理员 403 时降级为当前登录用户
  React.useEffect(() => {
    let cancelled = false;
    departmentsApi
      .getAllUsers()
      .then((res) => {
        if (!cancelled) setEmployees(res.data?.data || []);
      })
      .catch(() => {
        if (!cancelled) setEmployees([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const employeeOptions = useMemo(() => {
    const groups = new Map<string, string[]>();
    employees.forEach((emp) => {
      const name = (emp.nickname || emp.username || "").trim();
      if (!name) return;
      const depts = (emp.department_names || "")
        .split(/[,，、;；]/)
        .map((s) => s.trim())
        .filter(Boolean);
      (depts.length ? depts : ["未分配部门"]).forEach((dept) => {
        if (!groups.has(dept)) groups.set(dept, []);
        const list = groups.get(dept)!;
        if (!list.includes(name)) list.push(name);
      });
    });
    return Array.from(groups.entries()).map(([dept, names]) => ({
      label: dept,
      title: dept,
      options: names.map((name) => ({ label: name, value: name })),
    }));
  }, [employees]);

  // KPI 通知跳转：?record=xxx&tab=purchase|six_face|designer|review 直接打开对应弹窗；仅 tab 时切换待办筛选
  React.useEffect(() => {
    const record = searchParams.get("record");
    const tab = searchParams.get("tab");
    if (!record && !tab) return;
    if (tab && !record) {
      if (STATUS_FILTER_OPTIONS.some((o) => o.value === tab)) setStatusFilter([tab]);
      setSearchParams({}, { replace: true });
      return;
    }
    const openFor = (item: DevelopmentProject) => {
      if (tab === "purchase") {
        purchaseForm.setFieldsValue({ purchase_price: item.purchase_price, purchased: item.purchased || "未采购", purchase_note: item.purchase_note || "" });
        setPurchaseRecord(item);
      } else if (tab === "six_face" || tab === "warehouse") {
        openWarehouseModal(item);
      } else if (tab === "designer") {
        setDesignerImages(item.designer_images || []);
        setDesignerRecord(item);
      } else if (tab === "review") {
        setReviewRecord(item);
      }
      setSearchParams({}, { replace: true });
    };
    const found = items.find((i) => i.record_id === record);
    if (found) {
      openFor(found);
    } else if (!loading) {
      developmentBotApi
        .getDetail(record!)
        .then((res) => {
          if (res.data?.success && res.data.data) openFor(res.data.data);
          else message.warning("未找到对应新品记录");
        })
        .catch(() => message.warning("未找到对应新品记录或无权查看"));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, items, loading]);

  const selectedRecords = useMemo(() => items.filter((i) => selectedIds.has(i.record_id)), [items, selectedIds]);
  const replenishMissingRecords = useMemo(
    () => selectedRecords.filter((r) => !(r.store_quantities || []).some((s) => (s.store || "").trim() && (s.quantity || 0) > 0)),
    [selectedRecords],
  );

  const toggleSelect = (recordId: string, checked: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (checked) next.add(recordId);
      else next.delete(recordId);
      return next;
    });
  };

  const handleReplenishSubmit = async () => {
    if (selectedRecords.length === 0) return;
    if (replenishMissingRecords.length > 0) {
      message.warning(`以下新品未填写店铺采购数量，无法生成补货单：${replenishMissingRecords.map((r) => r.product_name_zh || r.title || r.record_id).join("、")}`);
      return;
    }
    setReplenishSaving(true);
    try {
      const res = await developmentBotApi.createReplenishment({
        notes: replenishNotes.trim() || undefined,
        items: selectedRecords.map((r) => ({ record_id: r.record_id })),
      });
      if (res.data?.success) {
        const d = res.data.data || {};
        const orders: { order_number?: string; store_group_name?: string }[] = d.orders || [];
        const orderText = orders.length
          ? `：${orders.map((o) => `${o.order_number || ""}（${o.store_group_name || "未分组"}）`).join("、")}`
          : "";
        message.success(`已生成 ${d.order_count ?? orders.length} 张补货单（${d.item_count ?? 0} 条明细）${orderText}，可在进销存-补货管理中查看`);
        setReplenishOpen(false);
        setSelectedIds(new Set());
        setReplenishNotes("");
        fetchData();
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "生成补货单失败，请稍后重试");
    } finally {
      setReplenishSaving(false);
    }
  };

  const handlePurchaseSave = async (values: any) => {
    if (!purchaseRecord) return;
    setPurchaseSaving(true);
    try {
      await developmentBotApi.updatePurchase(purchaseRecord.record_id, {
        purchase_price: values.purchase_price,
        purchased: values.purchased || "已采购",
        purchase_note: (values.purchase_note || "").trim() || undefined,
      });
      message.success("已保存采购信息");
      setPurchaseRecord(null);
      fetchData();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setPurchaseSaving(false);
    }
  };

  const handleWarehouseSave = async () => {
    if (!warehouseRecord) return;
    if (warehouseImages.length > 6) {
      message.error("六面图最多上传6张，请重新上传");
      return;
    }
    const missing: string[] = [];
    if (warehouseImages.length < 6) missing.push(`六面图上传（需6张，当前${warehouseImages.length}张）`);
    if (warehouseSizeImages.length === 0) missing.push("尺寸图上传");
    if (warehouseFlatImages.length === 0) missing.push("平铺图上传");
    if (missing.length > 0) {
      message.error(`缺少${missing.join("、")}，请重新上传`);
      return;
    }
    setWarehouseSaving(true);
    try {
      await developmentBotApi.updateWarehouse(warehouseRecord.record_id, {
        six_face_images: warehouseImages,
        size_images: warehouseSizeImages,
        flat_images: warehouseFlatImages,
        warehouse_note: warehouseNote.trim() || undefined,
      });
      message.success("已保存六面图、尺寸图、平铺图与仓库备注");
      setWarehouseRecord(null);
      fetchData();
    } catch (e: any) {
      const detail = e?.response?.data?.detail;
      const reason = typeof detail === "string" && detail ? detail : detail ? JSON.stringify(detail) : "网络异常";
      message.error(`保存失败：${reason}${reason.includes("请重新上传") ? "" : "，请重新上传"}`);
    } finally {
      setWarehouseSaving(false);
    }
  };

  const handleDesignerSave = async () => {
    if (!designerRecord) return;
    if (designerImages.length === 0) {
      message.warning("请先上传产品图片");
      return;
    }
    setDesignerSaving(true);
    try {
      await developmentBotApi.uploadDesignerImage(designerRecord.record_id, designerImages);
      message.success("产品图片已上传，完成日期已自动记录，并已推送管理层审核");
      setDesignerRecord(null);
      fetchData();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "上传失败，请稍后重试");
    } finally {
      setDesignerSaving(false);
    }
  };

  const handleReview = async (approved: boolean) => {
    if (!reviewRecord) return;
    setReviewSaving(true);
    try {
      await developmentBotApi.reviewImage(reviewRecord.record_id, approved);
      message.success(approved ? "审核通过，首页将展示该产品图片" : "已标记为不通过");
      setReviewRecord(null);
      fetchData();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "审核失败，请稍后重试");
    } finally {
      setReviewSaving(false);
    }
  };

  // 打开编辑弹窗并回填表单（关键词列在库中是合并值，回填到"英文标题关键词"，"关键词"留空避免重复）
  React.useEffect(() => {
    if (!editing) return;
    editForm.setFieldsValue({
      title: editing.title || "",
      product_title: editing.keywords || "",
      product_name_zh: editing.product_name_zh || "",
      category: editing.category || undefined,
      developer: editing.developer || undefined,
      urgency: editing.urgency || "一般",
      has_variant: editing.has_variant || "无变体",
      seasonality: editing.seasonality || undefined,
      competitors: editing.competitors || "",
      purchase_price: editing.purchase_price ?? undefined,
      de_keywords: editing.de_keywords || "",
      en_keywords: editing.en_keywords || "",
      au_keywords: editing.au_keywords || "",
      development_date: editing.development_date ? dayjs(editing.development_date) : undefined,
      reference_images: editing.purchase_images || [],
      store_rows: (editing.store_quantities && editing.store_quantities.length > 0
        ? editing.store_quantities.map((s) => ({
            // 每行单选一个店铺：具体店铺名直接选中；历史分组名/已删除店铺归入「已选历史项」
            path: s.store,
            quantity: s.quantity,
          }))
        : [{ path: undefined, quantity: undefined }]),
      purchase_items: editing.purchase_items && editing.purchase_items.length > 0
        ? editing.purchase_items.map((it) => ({ link: it.link || "", images: it.images || [], info: it.info || "" }))
        : [{ link: "", images: [], info: "" }],
      purchase_info: editing.purchase_info || "",
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing, editForm]);

  const handleEditSave = async (values: any) => {
    if (!editing) return;
    const payload: ProductDevelopmentPayload = {
      title: values.title?.trim() || "",
      product_title: values.product_title?.trim() || "",
      product_name_zh: values.product_name_zh?.trim() || "",
      category: values.category || "",
      developer: values.developer || "",
      urgency: values.urgency || "一般",
      has_variant: values.has_variant === "有变体" ? "有变体" : "无变体",
      seasonality: values.seasonality || "",
      competitors: values.competitors?.trim() || "",
      purchase_price: values.purchase_price,
      de_keywords: values.de_keywords?.trim() || "",
      en_keywords: values.en_keywords?.trim() || "",
      au_keywords: values.au_keywords?.trim() || "",
      development_date: values.development_date ? dayjs(values.development_date).format("YYYY-MM-DD") : "",
      reference_images: values.reference_images || [],
      // 每行单选一个店铺（兼容旧版数组值取第一个）；多行提交多条 {store, quantity}
      related_store: Array.from(new Set(
        (values.store_rows || []).map((r: any) => {
          const p = r?.path;
          const name = typeof p === "string" ? p : Array.isArray(p) ? p[0] : "";
          return (name || "").trim();
        }).filter(Boolean),
      )).join("，") || undefined,
      store_quantities: (values.store_rows || [])
        .map((r: any) => {
          const p = r?.path;
          const name = typeof p === "string" ? p : Array.isArray(p) ? p[0] : "";
          return { store: (name || "").trim(), quantity: r?.quantity ?? 0 };
        })
        .filter((s: any) => s.store),
      purchase_items: (values.purchase_items || [])
        .map((it: any) => ({ link: (it?.link || "").trim() || undefined, images: it?.images || [], info: (it?.info || "").trim() || undefined }))
        .filter((it: any) => it.link || (it.images && it.images.length) || it.info),
      purchase_info: values.purchase_info?.trim() || undefined,
      warehouse_note: values.warehouse_note?.trim() || undefined,
    };
    setSavingEdit(true);
    try {
      await developmentBotApi.update(editing.record_id, payload);
      message.success("已保存修改");
      setEditing(null);
      fetchData();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDelete = async (record: DevelopmentProject) => {
    try {
      await developmentBotApi.remove(record.record_id);
      message.success("已删除该新品记录");
      fetchData();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "删除失败，请稍后重试");
    }
  };

  // 生成采购单：按店铺分组采购数量在进销存采购管理创建采购单
  const [orderingId, setOrderingId] = useState<string | null>(null);
  const handleCreatePurchaseOrder = async (record: DevelopmentProject) => {
    setOrderingId(record.record_id);
    try {
      const res = await developmentBotApi.createPurchaseOrder(record.record_id);
      message.success(`已生成采购单 ${res.data?.data?.order_number || ""}`);
      fetchData();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "生成采购单失败，请稍后重试");
    } finally {
      setOrderingId(null);
    }
  };

  // 回传飞书：新增/修改多维表记录并回传记录 ID
  const [pushingId, setPushingId] = useState<string | null>(null);
  const handlePushToFeishu = async (record: DevelopmentProject) => {
    setPushingId(record.record_id);
    try {
      const res = await developmentBotApi.pushToFeishu(record.record_id);
      const d = res.data?.data || {};
      message.success(
        d.mode === "created"
          ? `已新增飞书记录 ${d.record_id}（回填 ${d.fields_filled ?? 0} 个字段${d.images_attached ? `，附图 ${d.images_attached} 张` : ""}）`
          : `已更新飞书记录 ${d.record_id}`,
      );
      fetchData();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "回传飞书失败，请稍后重试");
    } finally {
      setPushingId(null);
    }
  };

  // 飞书多维表双向同步：分步执行（拉取→分批回传），弹窗展示进度；离开页面自动停止后续批次
  const [syncOpen, setSyncOpen] = useState(false);
  const [syncStage, setSyncStage] = useState<"pull" | "push" | "done">("pull");
  const [syncInfo, setSyncInfo] = useState<{
    feishu_updated: number;
    feishu_created: number;
    pendingTotal: number;
    pushed: number;
    failed: string[];
    warnings: string[];
  }>({ feishu_updated: 0, feishu_created: 0, pendingTotal: 0, pushed: 0, failed: [], warnings: [] });
  const syncAbortRef = React.useRef(false);
  // 组件卸载（切换到其他模块）时置中断标记，停止发送后续回传批次
  React.useEffect(() => () => { syncAbortRef.current = true; }, []);

  const handleFeishuSync = async () => {
    setSyncOpen(true);
    setSyncStage("pull");
    syncAbortRef.current = false;
    setSyncInfo({ feishu_updated: 0, feishu_created: 0, pendingTotal: 0, pushed: 0, failed: [], warnings: [] });
    let pushed = 0;
    const failed: string[] = [];
    const warnings: string[] = [];
    try {
      // 拉取改为后台任务 + 轮询，避免整表拉取耗时触发 nginx 60s 超时
      const startRes = await developmentBotApi.feishuSyncPullStart();
      const jobId = startRes.data?.data?.job_id;
      if (!jobId) throw new Error("未获取到同步任务ID");
      let d: any = null;
      let pollErrors = 0;
      while (true) {
        if (syncAbortRef.current) break;
        await new Promise((resolve) => setTimeout(resolve, 2000));
        let st: any = null;
        try {
          const stRes = await developmentBotApi.feishuSyncPullStatus(jobId);
          st = stRes.data?.data || {};
          pollErrors = 0;
        } catch (pollErr: any) {
          // 偶发网络抖动/网关超时：连续失败 4 次才判失败，避免误报“同步失败”（后台任务其实仍在执行）
          pollErrors += 1;
          if (pollErrors >= 4) throw pollErr;
          continue;
        }
        if (st.status === "done") { d = st.result || {}; break; }
        if (st.status === "error") {
          const err: any = new Error(st.error || "飞书拉取失败");
          err.response = { data: { detail: st.error || "飞书拉取失败" } };
          throw err;
        }
      }
      if (!d) {
        setSyncStage("done");
        return;
      }
      const pending: { record_id: string; name: string }[] = d.pending || [];
      (d.warnings || []).forEach((w: string) => warnings.push(w));
      setSyncInfo((s) => ({
        ...s,
        feishu_updated: d.feishu_updated ?? 0,
        feishu_created: d.feishu_created ?? 0,
        pendingTotal: pending.length,
        warnings: [...warnings],
      }));
      setSyncStage("push");
      for (let i = 0; i < pending.length; i += 20) {
        if (syncAbortRef.current) break;
        const ids = pending.slice(i, i + 20).map((p) => p.record_id);
        try {
          const r = await developmentBotApi.feishuSyncPush(ids);
          pushed += r.data?.data?.pushed ?? 0;
          (r.data?.data?.failed || []).forEach((f: string) => failed.push(f));
          (r.data?.data?.warnings || []).forEach((w: string) => { if (!warnings.includes(w)) warnings.push(w); });
        } catch (e: any) {
          failed.push(e?.response?.data?.detail || "批次推送失败");
        }
        setSyncInfo((s) => ({ ...s, pushed, failed: [...failed], warnings: [...warnings] }));
      }
      setSyncStage("done");
      if (!syncAbortRef.current) {
        fetchData();
        message.success(
          `飞书同步完成：更新 ${d.feishu_updated ?? 0} 条，新建 ${d.feishu_created ?? 0} 条，回传 ${pushed} 条${failed.length ? `，失败 ${failed.length} 条` : ""}`,
        );
      }
    } catch (e: any) {
      setSyncStage("done");
      message.error(e?.response?.data?.detail || "飞书同步失败，请稍后重试");
    }
  };

  // 领星在售 Listing -> 开发机器人：预览 -> 异步执行 -> 轮询进度
  const [lxOpen, setLxOpen] = useState(false);
  const [lxPreviewLoading, setLxPreviewLoading] = useState(false);
  const [lxPreview, setLxPreview] = useState<LingxingImportPreview | null>(null);
  const [lxPreviewError, setLxPreviewError] = useState<string | null>(null);
  const [lxCreateProducts, setLxCreateProducts] = useState(true);
  const [lxRunning, setLxRunning] = useState(false);
  const [lxJob, setLxJob] = useState<LingxingImportJob | null>(null);
  const [lxResult, setLxResult] = useState<LingxingImportResult | null>(null);
  const lxAbortRef = React.useRef(false);
  React.useEffect(() => () => { lxAbortRef.current = true; }, []);

  const loadLingxingPreview = async () => {
    setLxPreviewLoading(true);
    setLxPreviewError(null);
    try {
      const res = await developmentBotApi.lingxingImportPreview(true);
      setLxPreview(res.data?.data || null);
    } catch (e: any) {
      const detail = e?.response?.data?.detail || e?.message || "加载领星导入预览失败";
      setLxPreviewError(detail);
    } finally {
      setLxPreviewLoading(false);
    }
  };

  const openLingxingImport = () => {
    setLxOpen(true);
    setLxPreview(null);
    setLxPreviewError(null);
    setLxJob(null);
    setLxResult(null);
    setLxRunning(false);
    setLxCreateProducts(true);
    lxAbortRef.current = false;
    void loadLingxingPreview();
  };

  const closeLingxingImport = () => {
    if (lxRunning) return;
    lxAbortRef.current = true;
    setLxOpen(false);
  };

  const handleLingxingImport = async () => {
    if (!lxPreview?.new_names || lxRunning) return;
    setLxRunning(true);
    setLxResult(null);
    setLxJob({
      status: "running",
      stage: "starting",
      processed: 0,
      total: lxPreview.new_names,
      inserted: 0,
      product_linked: 0,
      product_created: 0,
      failed: 0,
    });
    lxAbortRef.current = false;
    try {
      const startRes = await developmentBotApi.lingxingImportRunStart(lxCreateProducts);
      const jobId = startRes.data?.data?.job_id;
      if (!jobId) throw new Error("未获取到导入任务 ID");

      let pollErrors = 0;
      while (true) {
        if (lxAbortRef.current) break;
        await new Promise((resolve) => setTimeout(resolve, 2000));
        let job: LingxingImportJob | null = null;
        try {
          const statusRes = await developmentBotApi.lingxingImportRunStatus(jobId);
          job = statusRes.data?.data || null;
          pollErrors = 0;
        } catch (pollErr: any) {
          pollErrors += 1;
          if (pollErrors >= 4) throw pollErr;
          continue;
        }
        if (!job) continue;
        setLxJob(job);
        if (job.status === "done") {
          const result = job.result || null;
          setLxResult(result);
          if (result) {
            if (result.failed > 0) {
              message.warning(`导入完成：新增 ${result.inserted} 条，失败 ${result.failed} 条`);
            } else {
              message.success(`领星导入完成：新增 ${result.inserted} 条，新建产品 ${result.product_created} 个`);
            }
          }
          fetchData();
          break;
        }
        if (job.status === "error") {
          throw new Error(job.error || "领星导入失败");
        }
      }
    } catch (e: any) {
      const detail = e?.response?.data?.detail || e?.message || "领星导入失败，请稍后重试";
      setLxJob({ status: "error", error: detail });
      message.error(detail);
    } finally {
      setLxRunning(false);
    }
  };

  // 复制商品：以原记录字段生成一条新记录（开发人员为当前账号），随后可编辑修改
  const handleCopyProduct = async (record: DevelopmentProject) => {
    setCopyingId(record.record_id);
    try {
      const payload: ProductDevelopmentPayload = {
        title: record.title || "",
        product_title: record.keywords || "",
        product_name_zh: record.product_name_zh || "",
        category: record.category || "",
        developer: user?.nickname || record.developer || "",
        urgency: record.urgency || "一般",
        has_variant: record.has_variant || "无变体",
        seasonality: record.seasonality || "",
        competitors: record.competitors || "",
        purchase_price: record.purchase_price,
        de_keywords: record.de_keywords || "",
        en_keywords: record.en_keywords || "",
        au_keywords: record.au_keywords || "",
        development_date: dayjs().format("YYYY-MM-DD"),
        reference_images: record.purchase_images || [],
        related_store: record.related_store || undefined,
        store_quantities: record.store_quantities,
        purchase_items: record.purchase_items,
        purchase_info: record.purchase_info || undefined,
        warehouse_note: record.warehouse_note || undefined,
      };
      await developmentBotApi.create(payload);
      message.success("已复制为一条新品记录，可点击「编辑」修改内容");
      fetchData();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "复制失败，请稍后重试");
    } finally {
      setCopyingId(null);
    }
  };

  return (
    <div style={{ height: "100%", overflowY: "auto", background: "#fff" }}>
      <CardOpBtnStyle />
      <div style={{ padding: "24px 28px 40px", maxWidth: 1720, margin: "0 auto" }}>
        <Card bordered={false} style={{ marginBottom: 20 }} styles={{ body: { padding: "22px 26px" } }}>
          <Space align="start" size={14}>
            <div style={{ width: 44, height: 44, borderRadius: 12, display: "grid", placeItems: "center", background: "#e0e7ff", color: "#4338ca" }}><Rocket size={23} /></div>
            <div>
              <Title level={2} style={{ margin: 0 }}>开发机器人</Title>
            </div>
          </Space>
          <div style={{ marginTop: 22, display: "flex", justifyContent: "space-between", gap: 16, flexWrap: "wrap" }}>
            <Space wrap>
              <Input
                allowClear
                prefix={<Search size={16} />}
                placeholder="搜索 ASIN / SKU / 中文名"
                value={searchInput}
                onChange={(event) => setSearchInput(event.target.value)}
                style={{ width: 250 }}
              />
              <Select
                placeholder="类目"
                options={[...filterOptions.categories.map((c) => ({ label: c, value: c })), ...categorySelectOptions]}
                value={categoryFilter}
                onChange={(v) => { setCategoryFilter(v === "__add_category__" ? undefined : v); if (v === "__add_category__") { setCategoryName(""); setCategoryModalOpen(true); } else { setPage(1); } }}
                allowClear
                showSearch
                optionFilterProp="label"
                style={{ width: 150 }}
              />
              <Select
                placeholder="紧急程度"
                options={filterOptions.urgencies.map((u) => ({ label: u, value: u }))}
                value={urgencyFilter}
                onChange={(v) => { setUrgencyFilter(v); setPage(1); }}
                allowClear
                style={{ width: 120 }}
              />
              <Select
                placeholder="季节性"
                options={filterOptions.seasonalities.map((s) => ({ label: s, value: s }))}
                value={seasonalityFilter}
                onChange={(v) => { setSeasonalityFilter(v); setPage(1); }}
                allowClear
                showSearch
                optionFilterProp="label"
                style={{ width: 130 }}
              />
              <Select
                placeholder="开发人员"
                options={filterOptions.developers.map((d) => ({ label: d, value: d }))}
                value={developerFilter}
                onChange={(v) => { setDeveloperFilter(v); setPage(1); }}
                allowClear
                showSearch
                optionFilterProp="label"
                style={{ width: 130 }}
              />
              <DatePicker.RangePicker
                placeholder={["开始日期", "结束日期"]}
                value={dateFilter}
                onChange={(v) => { setDateFilter(v); setPage(1); }}
                allowClear
                style={{ width: 250 }}
              />
              <Select
                placeholder="状态筛选"
                options={STATUS_FILTER_OPTIONS}
                mode="multiple"
                value={statusFilter}
                onChange={(v) => { setStatusFilter(v); setPage(1); }}
                allowClear
                maxTagCount={2}
                style={{ width: 240 }}
              />
              <Select
                placeholder="信息缺失"
                options={MISSING_FIELD_OPTIONS}
                mode="multiple"
                value={missingFilter}
                onChange={(v) => { setMissingFilter(v); setPage(1); }}
                allowClear
                showSearch
                optionFilterProp="label"
                maxTagCount={2}
                style={{ width: 220 }}
              />
              <Button
                icon={<RotateCcw size={15} />}
                onClick={() => {
                  setSearchInput("");
                  setSearch("");
                  setCategoryFilter(undefined);
                  setUrgencyFilter(undefined);
                  setSeasonalityFilter(undefined);
                  setDeveloperFilter(undefined);
                  setDateFilter(null);
                  setStatusFilter(undefined);
                  setMissingFilter(undefined);
                  setPage(1);
                }}
              >
                重置
              </Button>
              <Button icon={<RefreshCw size={15} />} onClick={() => fetchData()}>刷新</Button>
              {(roles?.can_sync ?? roles?.is_admin) && (
                <>
                  <Button icon={<Download size={15} />} onClick={openLingxingImport}>从领星导入</Button>
                  <Button icon={<Rocket size={15} />} onClick={handleFeishuSync}>同步飞书</Button>
                </>
              )}
            </Space>
            <Button type="primary" icon={<Plus size={16} />} onClick={() => navigate("/development/new")}>添加新品</Button>
          </div>
        </Card>

        <Spin spinning={loading}>
          {selectedRecords.length > 0 && (
            <Alert
              style={{ marginBottom: 16 }}
              type="info"
              showIcon={false}
              message={
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
                  <span>已勾选 <Text strong>{selectedRecords.length}</Text> 件商品</span>
                  <Space>
                    <Button type="primary" icon={<ShoppingCart size={15} />} onClick={() => setReplenishOpen(true)}>生成补货单</Button>
                    <Button onClick={() => setSelectedIds(new Set())}>取消勾选</Button>
                  </Space>
                </div>
              }
            />
          )}
          {items.length === 0 && !loading ? (
            <Card bordered={false}><Empty description="暂无新品记录，点击右上角「添加新品」开始录入" /></Card>
          ) : (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(262px, 1fr))", gap: 18 }}>
              {items.map((product) => {
                const reviewText = product.image_review || "";
                const reviewed = reviewText.includes("通过") && !reviewText.includes("不通过");
                // 只显示美工图片；未审核一律不显示图片
                const displayImages = reviewed ? product.designer_images || [] : [];
                const hasRoleAction = roles?.can_purchase || roles?.can_warehouse || roles?.can_design || roles?.can_review;
                const devInfo = [product.developer, product.development_date].filter(Boolean).join(" · ") || "-";
                return (
                <div key={product.record_id}>
                  <Card
                    bordered={false}
                    styles={{ body: { padding: 0 } }}
                    hoverable
                    actions={[
                      <div key="ops" style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: 2, width: "100%" }}>
                        <Tooltip title="编辑商品信息">
                          <Button className="card-op-btn" type="text" icon={<Pencil size={16} />} onClick={() => setEditing(product)} />
                        </Tooltip>
                        <Tooltip title="复制为一条新品，可再编辑">
                          <Button className="card-op-btn" type="text" icon={<Copy size={16} />} loading={copyingId === product.record_id} onClick={() => handleCopyProduct(product)} />
                        </Tooltip>
                        <span style={{ width: 1, height: 16, background: "#e2e8f0", margin: "0 6px" }} />
                        <Tooltip title="回传飞书多维表（已存在则修改，否则新增并回传记录ID）">
                          <Button className="card-op-btn" type="text" icon={<Rocket size={16} />} loading={pushingId === product.record_id} onClick={() => handlePushToFeishu(product)} />
                        </Tooltip>
                        <DocButton record={product} canViewPurchase={canViewPurchase} />
                        {roles?.is_admin && (
                          <Popconfirm title="确认删除这条新品记录？" description="删除后不可恢复" okText="删除" cancelText="取消" okButtonProps={{ danger: true }} onConfirm={() => handleDelete(product)}>
                            <Tooltip title="删除（仅管理员）">
                              <Button className="card-op-btn" type="text" danger icon={<Trash2 size={16} />} />
                            </Tooltip>
                          </Popconfirm>
                        )}
                      </div>,
                    ]}
                  >
                    <div style={{ position: "relative" }}>
                      <ProductVisual images={displayImages} unapprovedWithImages={!reviewed && (product.designer_images || []).length > 0} />
                      <div style={{ position: "absolute", left: 10, top: 10, zIndex: 2 }}>
                        <Checkbox checked={selectedIds.has(product.record_id)} onChange={(e) => toggleSelect(product.record_id, e.target.checked)} />
                      </div>
                      {reviewed
                        ? <Tag color="green" style={{ position: "absolute", right: 12, top: 10, margin: 0 }}>已审核</Tag>
                        : reviewText.includes("不通过")
                          ? <Tag color="red" style={{ position: "absolute", right: 12, top: 10, margin: 0 }}>未通过</Tag>
                          : <Tag color="orange" style={{ position: "absolute", right: 12, top: 10, margin: 0 }}>未审核</Tag>}
                    </div>
                    <div style={{ padding: 16 }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <Text strong ellipsis={{ tooltip: product.product_name_zh }} style={{ flex: 1, minWidth: 0, fontSize: 14, lineHeight: "22px", color: "#1e293b" }}>{product.product_name_zh || "-"}</Text>
                        <Space size={4} style={{ flexShrink: 0 }}>
                          {product.urgency && <Tag color={urgencyTagColor(product.urgency)} style={{ margin: 0 }}>{product.urgency}</Tag>}
                          <Tag color={purchasedTagColor(product.purchased)} style={{ margin: 0 }}>{product.purchased || "未采购"}</Tag>
                        </Space>
                      </div>

                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
                        {product.product_code
                          ? <Tag color="blue" style={{ margin: 0, fontSize: 11, lineHeight: "18px" }}>{product.product_code}</Tag>
                          : <Tag style={{ margin: 0, fontSize: 11, lineHeight: "18px", color: "#94a3b8", borderColor: "#e2e8f0", background: "#f8fafc" }}>产品编码：暂无</Tag>}
                        {product.category && <Tag style={{ margin: 0, fontSize: 11, lineHeight: "18px", color: "#64748b", borderColor: "#e2e8f0", background: "#f8fafc" }}>{product.category}</Tag>}
                      </div>

                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginTop: 8 }}>
                        <Text type="secondary" style={{ fontSize: 12, color: "#64748b", minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{devInfo}</Text>
                        {canViewPurchase && product.purchase_price != null && (
                          <Text strong style={{ fontSize: 12, color: "#1e293b", flexShrink: 0 }}>¥{Number(product.purchase_price).toFixed(2)}</Text>
                        )}
                      </div>

                      {hasRoleAction && (
                        <Space wrap size={6} style={{ marginTop: 10 }}>
                          {roles?.can_purchase && (
                            <Button size="small" icon={<span style={{ fontSize: 13, fontWeight: 600, lineHeight: 1 }}>¥</span>} onClick={() => { purchaseForm.setFieldsValue({ purchase_price: product.purchase_price, purchased: product.purchased || "未采购", purchase_note: product.purchase_note || "" }); setPurchaseRecord(product); }}>采购填写</Button>
                          )}
                          {roles?.can_warehouse && (
                            <Button size="small" icon={<Warehouse size={13} />} onClick={() => openWarehouseModal(product)}>仓库上传</Button>
                          )}
                          {roles?.can_design && (
                            <Button size="small" icon={<ImagePlus size={13} />} onClick={() => { setDesignerImages(product.designer_images || []); setDesignerRecord(product); }}>美工传图</Button>
                          )}
                          {roles?.can_review && (
                            <Button size="small" icon={<CheckCircle2 size={13} />} onClick={() => setReviewRecord(product)}>审核</Button>
                          )}
                        </Space>
                      )}

                      <Button
                        type="link"
                        size="small"
                        icon={<Info size={14} />}
                        style={{ padding: 0, marginTop: 12, height: "auto", fontSize: 12 }}
                        onClick={() => setDetailRecord(product)}
                      >
                        查看详情
                      </Button>
                    </div>
                  </Card>
                </div>
                );
              })}
            </div>
          )}

          <Modal
            open={categoryModalOpen}
            title="新增类目"
            okText="添加"
            cancelText="取消"
            confirmLoading={categorySaving}
            onOk={handleAddCategory}
            onCancel={() => setCategoryModalOpen(false)}
            destroyOnHidden
          >
            <Input
              placeholder="输入新类目名称（如 PARTY GAMES）"
              value={categoryName}
              maxLength={100}
              showCount
              autoFocus
              onChange={(e) => setCategoryName(e.target.value)}
              onPressEnter={handleAddCategory}
            />
            <Text type="secondary" style={{ fontSize: 12 }}>仅管理人员可添加，添加后可在类目筛选与新品表单中使用。</Text>
          </Modal>

          {/* 新品详情大弹窗 */}
          <Modal
            open={!!detailRecord}
            onCancel={() => setDetailRecord(null)}
            footer={null}
            width={960}
            title={
              detailRecord ? (
                <span style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                  <Info size={17} color="#1677ff" />
                  {detailRecord.product_name_zh || detailRecord.title || "新品详情"}
                  {detailRecord.product_code
                    ? <Tag color="blue" style={{ margin: 0 }}>{detailRecord.product_code}</Tag>
                    : <Tag style={{ margin: 0, color: "#94a3b8" }}>产品编码：暂无</Tag>}
                </span>
              ) : "新品详情"
            }
          >
            {detailRecord && (
              <div style={{ maxHeight: "72vh", overflowY: "auto", paddingRight: 6 }}>
                {(() => {
                  const reviewText = detailRecord.image_review || "";
                  const detailReviewed = reviewText.includes("通过") && !reviewText.includes("不通过");
                  const imgs = (detailReviewed ? detailRecord.designer_images || [] : [])
                    .filter((u) => /^(https?:\/\/|\/)/i.test(u));
                  return imgs.length > 0 ? (
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(120px, 1fr))", gap: 10 }}>
                      {imgs.map((u, i) => (
                        <img key={i} src={u} alt={`图${i + 1}`} loading="lazy"
                          style={{ width: "100%", height: 120, objectFit: "cover", borderRadius: 6, background: "#f8fafc" }}
                          onError={(e) => { e.currentTarget.style.visibility = "hidden"; }} />
                      ))}
                    </div>
                  ) : null;
                })()}

                <DetailSection title="基础资料">
                  <Descriptions column={2} size="small" bordered labelStyle={{ width: 110, color: "#64748b" }}>
                    <Descriptions.Item label="英文标题" span={2}>{detailRecord.title || "-"}</Descriptions.Item>
                    <Descriptions.Item label="关键词" span={2}>{detailRecord.keywords || "-"}</Descriptions.Item>
                    <Descriptions.Item label="产品中文名称">{detailRecord.product_name_zh || "-"}</Descriptions.Item>
                    <Descriptions.Item label="类目">{detailRecord.category || "-"}</Descriptions.Item>
                    <Descriptions.Item label="产品季节性">{detailRecord.seasonality || "-"}</Descriptions.Item>
                    <Descriptions.Item label="产品紧急度">{detailRecord.urgency || "-"}</Descriptions.Item>
                    <Descriptions.Item label="日期">{detailRecord.development_date || "-"}</Descriptions.Item>
                    <Descriptions.Item label="开发人员">{detailRecord.developer || "-"}</Descriptions.Item>
                    <Descriptions.Item label="关联店铺">{detailRecord.related_store || "-"}</Descriptions.Item>
                    <Descriptions.Item label="产品编码">{detailRecord.product_code || "暂无"}</Descriptions.Item>
                  </Descriptions>
                </DetailSection>

                <DetailSection title="Listing 内容（新品创作）">
                  <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 8 }}>
                    <Button
                      size="small"
                      icon={<RefreshCw size={13} />}
                      loading={listingGenerating}
                      onClick={regenerateDetailListing}
                    >
                      刷新生成
                    </Button>
                  </div>
                  {((detailRecord as any).listing_title || (detailRecord as any).listing_highlights
                    || (detailRecord as any).listing_bullets || (detailRecord as any).listing_description
                    || (detailRecord as any).listing_search_terms) ? (
                    <Descriptions column={1} size="small" bordered labelStyle={{ width: 120, color: "#64748b" }}>
                      <Descriptions.Item label="标题 Title">{(detailRecord as any).listing_title || "-"}</Descriptions.Item>
                      {(detailRecord as any).listing_highlights && (
                        <Descriptions.Item label="产品亮点 Highlights">
                          <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.8 }}>{(detailRecord as any).listing_highlights}</div>
                        </Descriptions.Item>
                      )}
                      <Descriptions.Item label="五点描述 Bullet Points">
                        <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.8 }}>{(detailRecord as any).listing_bullets || "-"}</div>
                      </Descriptions.Item>
                      <Descriptions.Item label="产品描述 Description">
                        <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.8 }}>{(detailRecord as any).listing_description || "-"}</div>
                      </Descriptions.Item>
                      <Descriptions.Item label="后台搜索词 Search Terms">
                        <div style={{ whiteSpace: "pre-wrap", lineHeight: 1.8 }}>{(detailRecord as any).listing_search_terms || "-"}</div>
                      </Descriptions.Item>
                      {(detailRecord as any).listing_updated_at && (
                        <Descriptions.Item label="Listing 更新时间">{(detailRecord as any).listing_updated_at}</Descriptions.Item>
                      )}
                    </Descriptions>
                  ) : (
                    <Text type="secondary" style={{ fontSize: 13 }}>
                      暂无 Listing 内容。确认已填写英文标题、关键词、类目、产品季节性后，点击「刷新生成」自动生成并保存。
                    </Text>
                  )}
                </DetailSection>

                {(detailRecord.platform_items || []).length > 0 && (
                  <DetailSection title="平台商品（产品库店铺对应）">
                    <div style={{ border: "1px solid #f0f0f0", borderRadius: 6, overflow: "hidden" }}>
                      <div style={{ display: "grid", gridTemplateColumns: "1.4fr 1.4fr 1fr", background: "#fafafa", padding: "8px 12px", fontWeight: 600, fontSize: 13, color: "#475569" }}>
                        <span>店铺</span><span>SKU</span><span>ASIN</span>
                      </div>
                      {(detailRecord.platform_items || []).map((it: { store?: string; sku?: string; asin?: string }, i: number) => (
                        <div key={i} style={{ display: "grid", gridTemplateColumns: "1.4fr 1.4fr 1fr", padding: "8px 12px", fontSize: 13, borderTop: i === 0 ? "none" : "1px solid #f0f0f0", color: "#334155" }}>
                          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{it.store || "-"}</span>
                          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{it.sku || "-"}</span>
                          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{it.asin || "-"}</span>
                        </div>
                      ))}
                    </div>
                  </DetailSection>
                )}

                <DetailSection title="价格与采购">
                  <Descriptions column={2} size="small" bordered labelStyle={{ width: 110, color: "#64748b" }}>
                    <Descriptions.Item label="采购状态" span={2}>
                      <Space size={8}>
                        <Tag color={purchasedTagColor(detailRecord.purchased)} style={{ margin: 0 }}>{detailRecord.purchased || "未采购"}</Tag>
                        {canViewPurchase && (detailRecord.purchased || "未采购") === "未采购" && (
                          <Button size="small" icon={<ShoppingCart size={13} />} loading={orderingId === detailRecord.record_id} onClick={() => handleCreatePurchaseOrder(detailRecord)}>
                            采购
                          </Button>
                        )}
                      </Space>
                    </Descriptions.Item>
                    {canViewPurchase && (
                      <Descriptions.Item label="采购备注" span={2}>{detailRecord.purchase_note || "-"}</Descriptions.Item>
                    )}
                    <Descriptions.Item label="竞品ASIN" span={2}>{detailRecord.competitors || "-"}</Descriptions.Item>
                    {(detailRecord.store_quantities || []).length > 0 && (
                      <Descriptions.Item label="店铺采购数量" span={2}>
                        <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                          {detailRecord.store_quantities!.map((s, i) => (
                            <Tag key={i} style={{ margin: 0 }}>{s.store} × {s.quantity}</Tag>
                          ))}
                        </div>
                      </Descriptions.Item>
                    )}
                  </Descriptions>
                  {canViewPurchase && ((detailRecord.purchase_items || []).length > 0 ? (
                    <div style={{ marginTop: 12 }}>
                      <Text strong style={{ display: "block", marginBottom: 8, fontSize: 13 }}>采购链接 / 图片 / 信息（一一对应）</Text>
                      {(detailRecord.purchase_items || []).map((it, i) => {
                        const imgs = (it.images || []).filter((u) => /^(https?:\/\/|\/)/i.test(u));
                        return (
                          <div key={i} style={{ border: "1px solid #f0f0f0", borderRadius: 8, padding: "10px 14px", marginBottom: 8, background: "#fafbfc" }}>
                            <div style={{ display: "flex", gap: 6, alignItems: "center", marginBottom: 6 }}>
                              <Tag color="blue">组 {i + 1}</Tag>
                              {it.link ? (
                                <a href={it.link} target="_blank" rel="noreferrer" style={{ wordBreak: "break-all", fontSize: 13 }}>{it.link}</a>
                              ) : (
                                <Text type="secondary" style={{ fontSize: 13 }}>无链接</Text>
                              )}
                            </div>
                            {it.info && (
                              <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word", fontSize: 13, color: "#334155", marginBottom: imgs.length ? 8 : 0 }}>{it.info}</div>
                            )}
                            {imgs.length > 0 && (
                              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                                {imgs.map((u, j) => (
                                  <img key={j} src={u} alt={`采购图${i + 1}-${j + 1}`} loading="lazy"
                                    style={{ width: 96, height: 96, objectFit: "cover", borderRadius: 6, background: "#f8fafc" }} />
                                ))}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  ) : (
                    <Descriptions column={1} size="small" bordered labelStyle={{ width: 110, color: "#64748b" }} style={{ marginTop: 12 }}>
                      <Descriptions.Item label="采购链接">
                        {(detailRecord.purchase_links || []).length > 0 ? (
                          <div>
                            {detailRecord.purchase_links!.map((l, i) => (
                              <a key={i} href={l} target="_blank" rel="noreferrer" style={{ display: "block", wordBreak: "break-all", lineHeight: 1.8 }}>{l}</a>
                            ))}
                          </div>
                        ) : "-"}
                      </Descriptions.Item>
                      <Descriptions.Item label="采购信息">
                        <div style={{ whiteSpace: "pre-wrap" }}>{detailRecord.purchase_info || "-"}</div>
                      </Descriptions.Item>
                    </Descriptions>
                  ))}
                </DetailSection>

                <DetailSection title="多语言资料">
                  <Descriptions column={1} size="small" bordered labelStyle={{ width: 110, color: "#64748b" }}>
                    <Descriptions.Item label="德语关键词">{detailRecord.de_keywords || "-"}</Descriptions.Item>
                    <Descriptions.Item label="英语关键词">{detailRecord.en_keywords || "-"}</Descriptions.Item>
                    <Descriptions.Item label="澳洲关键词">{detailRecord.au_keywords || "-"}</Descriptions.Item>
                  </Descriptions>
                </DetailSection>

                <DetailSection title="部门协作">
                  <Descriptions column={2} size="small" bordered labelStyle={{ width: 110, color: "#64748b" }}>
                    <Descriptions.Item label="图片审核">{detailRecord.image_review || "未审核"}</Descriptions.Item>
                    <Descriptions.Item label="完成图片日期">{detailRecord.designer_complete_date || "-"}</Descriptions.Item>
                    <Descriptions.Item label="仓库备注" span={2}>{detailRecord.warehouse_note || "-"}</Descriptions.Item>
                  </Descriptions>
                </DetailSection>

                {(() => {
                  const renderImageSection = (title: string, urls?: string[]) => {
                    const imgs = (urls || []).filter((u: string) => /^(https?:\/\/|\/)/i.test(u));
                    if (imgs.length === 0) return null;
                    return (
                      <DetailSection title={`${title}（${imgs.length}张）`}>
                        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(120px, 1fr))", gap: 10 }}>
                          {imgs.map((u: string, i: number) => (
                            <SafeImage key={`${u}-${i}`} src={u} alt={`${title}${i + 1}`} />
                          ))}
                        </div>
                      </DetailSection>
                    );
                  };
                  return (
                    <>
                      {renderImageSection("六面图", detailRecord.six_face_images)}
                      {renderImageSection("尺寸图", detailRecord.size_images)}
                      {renderImageSection("平铺图", detailRecord.flat_images)}
                    </>
                  );
                })()}
              </div>
            )}
          </Modal>

          {total > 0 && (
            <div style={{ display: "flex", justifyContent: "center", marginTop: 24 }}>
              <Pagination
                current={page}
                pageSize={pageSize}
                total={total}
                showSizeChanger
                pageSizeOptions={[10, 20, 40, 80, 100]}
                showTotal={(t) => `共 ${t} 条`}
                onChange={(p, size) => {
                  if (size !== pageSize) {
                    setPageSize(size);
                    setPage(1);
                  } else {
                    setPage(p);
                  }
                }}
              />
            </div>
          )}
        </Spin>
      </div>

      <Modal
        open={!!editing}
        title="编辑新品记录"
        width={920}
        okText="保存"
        cancelText="取消"
        confirmLoading={savingEdit}
        onOk={() => editForm.submit()}
        onCancel={() => setEditing(null)}
        forceRender
      >
        <Form form={editForm} layout="vertical" onFinish={handleEditSave}>
          <Row gutter={[16, 0]}>
            <Col xs={24} md={8}>
              <Form.Item name="title" label="英文标题" rules={[{ required: true, message: "请输入英文标题" }, { max: 75, message: "英文标题不能超过 75 个字符" }]}>
                <Input placeholder="只填英文" showCount maxLength={75} />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="product_title" label="英文标题关键词" rules={[{ required: true, message: "请输入英文标题关键词" }]}>
                <Input.TextArea rows={1} placeholder="只填英文，多个关键词用逗号分隔" />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="product_name_zh" label="产品中文名称" rules={[{ required: true, message: "请输入产品中文名称" }]}>
                <Input placeholder="产品中文名称" />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="category" label="类目" rules={[{ required: true, message: "请选择类目" }]}>
                <Select showSearch optionFilterProp="label" placeholder="选择商品类目" options={[...CATEGORY_OPTIONS, ...categorySelectOptions.filter((o) => o.value !== "__add_category__")]} />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="seasonality" label="产品季节性">
                <Select showSearch optionFilterProp="label" placeholder="选择季节性" options={SEASONALITY_OPTIONS} />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="developer" label="开发人员" rules={[{ required: true, message: "请选择开发人员" }]}>
                <Select showSearch optionFilterProp="label" placeholder="选择开发人员" options={employeeOptions} />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="urgency" label="产品紧急度" rules={[{ required: true, message: "请选择紧急度" }]}>
                <Select options={URGENCY_OPTIONS} />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="development_date" label="日期" rules={[{ required: true, message: "请选择日期" }]}>
                <DatePicker style={{ width: "100%" }} />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="has_variant" label="是否有变体" rules={[{ required: true, message: "请选择是否有变体" }]}>
                <Select placeholder="请选择" options={HAS_VARIANT_OPTIONS} />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="purchase_price" label="进货价">
                <InputNumber min={0} precision={2} addonBefore="$" style={{ width: "100%" }} />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="competitors" label="竞品ASIN">
                <Input placeholder="多个 ASIN 用逗号分隔" />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="de_keywords" label="德语关键词">
                <Input.TextArea rows={1} placeholder="德语关键词，用逗号分隔" />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="en_keywords" label="英语关键词">
                <Input.TextArea rows={1} placeholder="英语关键词，用逗号分隔" />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="au_keywords" label="澳洲关键词">
                <Input.TextArea rows={1} placeholder="澳洲关键词，用逗号分隔" />
              </Form.Item>
            </Col>
          </Row>
          <div style={{ borderTop: "1px solid #f1f5f9", paddingTop: 14, marginTop: 4 }}>
            <Text strong style={{ display: "block", marginBottom: 6 }}>关联店铺与采购数量</Text>
            <Text type="secondary" style={{ fontSize: 12, display: "block", marginBottom: 10 }}>
              每行按地区 / 沃尔玛 / 海外仓 / TSA 分类单选一个店铺管理中的具体店铺；需要多个店铺时点「添加店铺行」分别选择并填写数量，保存后按店铺所属分组生成补货单。
            </Text>
            <Form.List name="store_rows">
              {(storeFields, { add: addStore, remove: removeStore }) => (
                <>
                  {storeFields.map((sf) => (
                    <div key={sf.key} style={{ display: "flex", gap: 8, marginBottom: 8, alignItems: "flex-start" }}>
                      <Form.Item name={[sf.name, "path"]} style={{ flex: 1, minWidth: 0, marginBottom: 0 }}>
                        <StoreGroupPicker />
                      </Form.Item>
                      <Form.Item name={[sf.name, "quantity"]} style={{ width: 120, marginBottom: 0 }}>
                        <InputNumber min={0} precision={0} placeholder="采购数量" style={{ width: "100%" }} />
                      </Form.Item>
                      {storeFields.length > 1 && (
                        <Button type="text" danger icon={<MinusCircle size={15} />} onClick={() => removeStore(sf.name)} />
                      )}
                    </div>
                  ))}
                  <Button type="dashed" size="small" icon={<PlusCircle size={15} />} onClick={() => addStore({ path: undefined, quantity: undefined })}>
                    添加店铺行
                  </Button>
                </>
              )}
            </Form.List>
          </div>
          <div style={{ borderTop: "1px solid #f1f5f9", paddingTop: 14, marginTop: 14 }}>
            <Text strong style={{ display: "block", marginBottom: 10 }}>采购链接 / 图片 / 信息（一一对应）</Text>
            <Form.List name="purchase_items">
              {(itemFields, { add: addItem, remove: removeItem }) => (
                <>
                  {itemFields.map((pf) => (
                    <div key={pf.key} style={{ border: "1px solid #f1f5f9", borderRadius: 8, padding: "12px 14px 4px", marginBottom: 10, background: "#fafbfc" }}>
                      <Form.Item name={[pf.name, "link"]} label={<Text type="secondary" style={{ fontSize: 12 }}>采购链接 {pf.name + 1}</Text>} style={{ marginBottom: 10 }}>
                        <Input placeholder="粘贴采购链接（1688/淘宝等）" allowClear />
                      </Form.Item>
                      <Form.Item name={[pf.name, "images"]} label={<Text type="secondary" style={{ fontSize: 12 }}>对应采购图片（支持拖拽上传）</Text>} style={{ marginBottom: 10 }}>
                        <ImagesUpload maxCount={9} placeholder="上传/拖入该链接的采购图片" />
                      </Form.Item>
                      <Form.Item name={[pf.name, "info"]} label={<Text type="secondary" style={{ fontSize: 12 }}>对应采购信息</Text>} style={{ marginBottom: 10 }}>
                        <Input.TextArea rows={2} maxLength={2000} placeholder="该链接对应的供应商、交期、质量要求等信息" />
                      </Form.Item>
                      {itemFields.length > 1 && (
                        <div style={{ textAlign: "right", paddingBottom: 6 }}>
                          <Button type="text" danger size="small" icon={<MinusCircle size={15} />} onClick={() => removeItem(pf.name)}>删除该组</Button>
                        </div>
                      )}
                    </div>
                  ))}
                  <Button type="dashed" size="small" icon={<PlusCircle size={15} />} onClick={() => addItem({ link: "", images: [], info: "" })}>
                    添加链接和图片
                  </Button>
                </>
              )}
            </Form.List>
            <Form.Item name="purchase_info" label="采购信息" style={{ marginTop: 14 }}>
              <Input.TextArea rows={3} maxLength={2000} showCount placeholder="供应商、交期、质量要求等采购信息" />
            </Form.Item>
            <Form.Item name="warehouse_note" label="仓库备注">
              <Input.TextArea rows={2} placeholder="填写仓库备注" />
            </Form.Item>
          </div>
          <Form.Item name="reference_images" label="采购图片">
            <ImagesUpload maxCount={9} placeholder="上传图片" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 勾选生成补货单：按新品的店铺采购数量生成 */}
      <Modal
        open={replenishOpen}
        title="生成进销存补货单"
        width={800}
        okText="生成补货单"
        cancelText="取消"
        confirmLoading={replenishSaving}
        okButtonProps={{ disabled: selectedRecords.length === 0 || replenishMissingRecords.length > 0 }}
        onOk={handleReplenishSubmit}
        onCancel={() => setReplenishOpen(false)}
      >
        <div style={{ marginBottom: 12 }}>
          <Text type="secondary">按新品的店铺采购数量生成补货单：每个店铺分组生成一张补货申请单（状态：待审批），明细即对应产品与数量（如 A美 × 70）。</Text>
        </div>
        {replenishMissingRecords.length > 0 && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message={`以下新品未填写店铺采购数量，无法生成补货单：${replenishMissingRecords.map((r) => r.product_name_zh || r.title || r.record_id).join("、")}`}
          />
        )}
        <div style={{ marginBottom: 12 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>补货单备注（可选）</Text>
          <Input style={{ marginTop: 4 }} value={replenishNotes} onChange={(e) => setReplenishNotes(e.target.value)} placeholder="备注" />
        </div>
        <div style={{ maxHeight: 340, overflowY: "auto", display: "grid", gap: 8 }}>
          {selectedRecords.map((r) => {
            const sqs = (r.store_quantities || []).filter((s) => (s.store || "").trim() && (s.quantity || 0) > 0);
            return (
              <div key={r.record_id} style={{ border: "1px solid #f1f5f9", borderRadius: 8, padding: "8px 12px" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <Text ellipsis={{ tooltip: r.title }} style={{ display: "block", maxWidth: "100%" }}>{r.title || "-"}</Text>
                    <Text type="secondary" style={{ fontSize: 12 }}>{r.product_code || "暂无"} · {r.product_name_zh || "-"}</Text>
                  </div>
                </div>
                <div style={{ marginTop: 6 }}>
                  {sqs.length > 0 ? (
                    <Space size={[6, 6]} wrap>
                      {sqs.map((s, i) => (
                        <Tag key={i} color="blue" style={{ margin: 0 }}>{s.store} × {s.quantity}</Tag>
                      ))}
                    </Space>
                  ) : (
                    <Text type="danger" style={{ fontSize: 12 }}>未填写店铺采购数量</Text>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </Modal>

      {/* 采购填写弹窗：采购状态 + 生成采购单按钮 + 采购链接/图片/信息 + 采购单价/状态/备注 */}
      <Modal
        open={!!purchaseRecord}
        title={`采购填写 - ${purchaseRecord?.product_name_zh || purchaseRecord?.title || ""}`}
        width={720}
        okText="保存"
        cancelText="取消"
        confirmLoading={purchaseSaving}
        onOk={() => purchaseForm.submit()}
        onCancel={() => setPurchaseRecord(null)}
        forceRender
      >
        {purchaseRecord && (
          <div style={{ marginBottom: 16 }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 8 }}>
              <Text strong style={{ fontSize: 13, display: "flex", alignItems: "center", gap: 8 }}>
                <span style={{ width: 3, height: 14, background: "#1677ff", borderRadius: 2, display: "inline-block" }} />
                采购链接信息
              </Text>
              <Space size={10}>
                <Tag color={purchasedTagColor(purchaseRecord.purchased)} style={{ margin: 0, fontSize: 13, padding: "3px 12px" }}>
                  {purchaseRecord.purchased || "未采购"}
                </Tag>
                {(purchaseRecord.purchased || "未采购") === "未采购" && (
                  <Button
                    icon={<ShoppingCart size={15} />}
                    loading={orderingId === purchaseRecord.record_id}
                    onClick={async () => {
                      await handleCreatePurchaseOrder(purchaseRecord);
                      setPurchaseRecord(null);
                    }}
                  >
                    采购
                  </Button>
                )}
              </Space>
            </div>
            {(purchaseRecord.store_quantities || []).length > 0 && (
              <div style={{ marginBottom: 12 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>采购店铺 / 数量：</Text>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 4 }}>
                  {purchaseRecord.store_quantities!.map((s, i) => (
                    <Tag key={i} style={{ margin: 0 }}>{s.store} × {s.quantity}</Tag>
                  ))}
                </div>
              </div>
            )}
            {(purchaseRecord.purchase_items || []).length > 0 ? (
              (purchaseRecord.purchase_items || []).map((it, i) => (
                <div key={i} style={{ border: "1px solid #f1f5f9", borderRadius: 8, padding: "8px 12px", marginBottom: 8, background: "#fafbfc" }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>采购组 {i + 1}</Text>
                  {it.link ? (
                    <div style={{ fontSize: 12, marginTop: 2 }}>
                      <Text type="secondary">链接：</Text>
                      <a href={it.link} target="_blank" rel="noreferrer" style={{ wordBreak: "break-all" }}>{it.link}</a>
                    </div>
                  ) : null}
                  {((it.images || []).filter((u) => /^(https?:\/\/|\/)/i.test(u))).length > 0 && (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                      {(it.images || []).filter((u) => /^(https?:\/\/|\/)/i.test(u)).map((u, j) => (
                        <img key={j} src={u} alt={`采购图${i + 1}-${j + 1}`} loading="lazy"
                          style={{ width: 72, height: 72, objectFit: "cover", borderRadius: 4, background: "#f8fafc" }}
                          onError={(e) => { e.currentTarget.style.visibility = "hidden"; }} />
                      ))}
                    </div>
                  )}
                  {it.info ? (
                    <div style={{ fontSize: 12, color: "#334155", marginTop: 6, whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                      <Text type="secondary">信息：</Text>{it.info}
                    </div>
                  ) : null}
                </div>
              ))
            ) : purchaseRecord.purchase_info ? (
              <div style={{ fontSize: 12, whiteSpace: "pre-wrap", wordBreak: "break-word", color: "#334155" }}>{purchaseRecord.purchase_info}</div>
            ) : (
              <Text type="secondary" style={{ fontSize: 12 }}>暂无采购链接信息</Text>
            )}
          </div>
        )}
        <Form form={purchaseForm} layout="vertical" onFinish={handlePurchaseSave}>
          <Form.Item name="purchase_price" label="采购单价" rules={[{ required: true, message: "请输入采购单价" }]}>
            <InputNumber min={0} precision={2} addonBefore="¥" style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="purchased" hidden>
            <Input />
          </Form.Item>
          <Form.Item name="purchase_note" label="采购备注">
            <Input.TextArea rows={3} maxLength={500} showCount placeholder="选填，如供应商、交期、质量要求等" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 仓库上传六面图/尺寸图/平铺图 + 仓库备注弹窗 */}
      <Modal
        open={!!warehouseRecord}
        title={`仓库上传 - ${warehouseRecord?.product_name_zh || warehouseRecord?.title || ""}`}
        width={760}
        okText="保存"
        cancelText="取消"
        confirmLoading={warehouseSaving}
        onOk={handleWarehouseSave}
        onCancel={() => setWarehouseRecord(null)}
      >
        <Text type="secondary" style={{ display: "block", marginBottom: 12 }}>
          六面图须上传满 6 张，尺寸图、平铺图须至少上传 1 张，齐全后方可保存。
        </Text>
        <Form.Item label="六面图（必传6张）" required style={{ marginBottom: 16 }}>
          <ImagesUpload maxCount={6} placeholder="上传六面图" value={warehouseImages} onChange={setWarehouseImages} />
        </Form.Item>
        <Form.Item label="尺寸图（必传）" required style={{ marginBottom: 16 }}>
          <Text type="secondary" style={{ display: "block", marginBottom: 8 }}>
            需将尺子比量产品进行拍摄，并保证画面清晰、可看清尺子刻度。
          </Text>
          <ImagesUpload maxCount={0} placeholder="上传尺寸图" value={warehouseSizeImages} onChange={setWarehouseSizeImages} />
        </Form.Item>
        <Form.Item label="平铺图（必传）" required style={{ marginBottom: 16 }}>
          <Text type="secondary" style={{ display: "block", marginBottom: 8 }}>
            请尽量拍摄清晰。
          </Text>
          <ImagesUpload maxCount={0} placeholder="上传平铺图" value={warehouseFlatImages} onChange={setWarehouseFlatImages} />
        </Form.Item>
        <Form.Item label="仓库备注" style={{ marginBottom: 0 }}>
          <Input.TextArea rows={3} value={warehouseNote} onChange={(e) => setWarehouseNote(e.target.value)} placeholder="填写仓库备注" />
        </Form.Item>
      </Modal>

      {/* 美工上传产品图片弹窗 */}
      <Modal
        open={!!designerRecord}
        title={`美工上传产品图片 - ${designerRecord?.product_name_zh || designerRecord?.title || ""}`}
        width={760}
        okText="提交并推送审核"
        cancelText="取消"
        confirmLoading={designerSaving}
        onOk={handleDesignerSave}
        onCancel={() => setDesignerRecord(null)}
      >
        <Text type="secondary" style={{ display: "block", marginBottom: 12 }}>
          提交后系统自动生成「完成图片日期」，并推送管理层负责人审核；审核通过后开发机器人首页将展示该产品图片。
        </Text>
        <ImagesUpload
          maxCount={9}
          placeholder="上传产品图片"
          value={designerImages}
          onChange={setDesignerImages}
          customName={(_f, i) => buildDevImageName(designerRecord?.product_name_zh, designerRecord?.development_date, i)}
        />
      </Modal>

      {/* 管理层审核弹窗 */}
      <Modal
        open={!!reviewRecord}
        title={`产品图片审核 - ${reviewRecord?.product_name_zh || reviewRecord?.title || ""}`}
        width={820}
        cancelText="关闭"
        footer={null}
        onCancel={() => setReviewRecord(null)}
      >
        {(reviewRecord?.designer_images || []).length > 0 ? (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(140px, 1fr))", gap: 8, marginBottom: 16 }}>
            {reviewRecord!.designer_images!.map((url, i) => (
              <img key={i} src={url} alt={`产品图${i + 1}`} style={{ width: "100%", height: 120, objectFit: "cover", borderRadius: 8, background: "#f8fafc" }} />
            ))}
          </div>
        ) : (
          <Text type="secondary">该记录尚未上传产品图片</Text>
        )}
        {reviewRecord?.designer_complete_date && (
          <div style={{ marginBottom: 12, fontSize: 13, color: "#64748b" }}>完成图片日期：{reviewRecord.designer_complete_date}（美工：{reviewRecord.designer_images?.length || 0} 张）</div>
        )}
        <Space style={{ display: "flex", justifyContent: "flex-end" }}>
          <Popconfirm title="确认不通过？" okText="确认" cancelText="取消" onConfirm={() => handleReview(false)}>
            <Button danger disabled={reviewSaving || !(reviewRecord?.designer_images || []).length}>不通过</Button>
          </Popconfirm>
          <Button type="primary" loading={reviewSaving} disabled={!(reviewRecord?.designer_images || []).length} onClick={() => handleReview(true)}>审核通过</Button>
        </Space>
      </Modal>

      {/* 飞书双向同步进度弹窗：拉取（单次请求）→ 分批回传（进度条），切走页面会停止后续批次 */}
      <Modal
        open={syncOpen}
        title={<span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}><Rocket size={17} />飞书多维表同步</span>}
        footer={syncStage === "done" ? [<Button key="ok" type="primary" onClick={() => setSyncOpen(false)}>完成</Button>] : null}
        closable={syncStage === "done"}
        maskClosable={false}
        onCancel={() => setSyncOpen(false)}
        width={460}
      >
        {syncStage === "pull" && (
          <div style={{ textAlign: "center", padding: "18px 0" }}>
            <Spin />
            <div style={{ marginTop: 14, color: "#64748b", fontSize: 13 }}>正在拉取飞书多维表最新数据并更新本地…</div>
          </div>
        )}
        {syncStage === "push" && (
          <div style={{ padding: "8px 0" }}>
            <div style={{ marginBottom: 10, fontSize: 13, color: "#334155" }}>
              本地更新 <b>{syncInfo.feishu_updated}</b> 条，新建 <b>{syncInfo.feishu_created}</b> 条；正在回传新品 {syncInfo.pushed}/{syncInfo.pendingTotal}
            </div>
            <Progress
              percent={syncInfo.pendingTotal ? Math.round((syncInfo.pushed / syncInfo.pendingTotal) * 100) : 100}
              status="active"
            />
            {syncInfo.failed.length > 0 && (
              <div style={{ marginTop: 10, fontSize: 12, color: "#dc2626", maxHeight: 90, overflowY: "auto" }}>
                {syncInfo.failed.map((f, i) => <div key={i}>· {f}</div>)}
              </div>
            )}
          </div>
        )}
        {syncStage === "done" && (
          <div style={{ padding: "6px 0", fontSize: 13, color: "#334155" }}>
            <div>同步完成：本地更新 <b>{syncInfo.feishu_updated}</b> 条，新建 <b>{syncInfo.feishu_created}</b> 条，回传飞书 <b>{syncInfo.pushed}/{syncInfo.pendingTotal}</b> 条。</div>
            {syncInfo.failed.length > 0 && (
              <div style={{ marginTop: 10, fontSize: 12, color: "#dc2626", maxHeight: 120, overflowY: "auto" }}>
                {syncInfo.failed.map((f, i) => <div key={i}>· {f}</div>)}
              </div>
            )}
            {syncInfo.warnings.length > 0 && (
              <div style={{ marginTop: 10, fontSize: 12, color: "#b45309", background: "#fffbeb", border: "1px solid #fde68a", borderRadius: 6, padding: "8px 10px", maxHeight: 120, overflowY: "auto" }}>
                {syncInfo.warnings.map((w, i) => <div key={i}>· {w}</div>)}
              </div>
            )}
          </div>
        )}
      </Modal>

      {/* 领星在售 Listing -> 开发机器人：预览、执行进度、结果 */}
      <Modal
        open={lxOpen}
        title={<span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}><Download size={17} />从领星导入在售商品</span>}
        width={760}
        closable={!lxRunning}
        maskClosable={false}
        onCancel={closeLingxingImport}
        footer={
          lxRunning ? null : [
            <Button key="close" onClick={closeLingxingImport}>{lxResult ? "完成" : "取消"}</Button>,
            lxJob?.status === "error" ? (
              <Button key="retry" type="primary" onClick={() => void handleLingxingImport()}>重试导入</Button>
            ) : null,
            !lxResult && lxPreview && lxPreview.new_names > 0 && lxJob?.status !== "error" ? (
              <Button key="run" type="primary" onClick={() => void handleLingxingImport()}>
                开始导入 {lxPreview.new_names} 个品名
              </Button>
            ) : null,
          ].filter(Boolean)
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="导入口径"
          description="只处理领星在售（status=1）、未软删且有中文本地名的 Listing；按归一化中文品名折叠，同一品名在多店铺/多站点/MSKU/ASIN 下的 offer 合并为一条开发机器人记录，完整 offer 明细写入 lingxing_data。开发机器人中任意来源已有相同中文名都会跳过；产品编码复用产品管理「精确同名 → LIKE 包含 → 新建成品」策略。导入记录暂无飞书记录 ID，下次飞书整表同步时会按页面手工新建相同规则回传多维表。"
        />

        {lxPreviewLoading && (
          <div style={{ textAlign: "center", padding: "28px 0" }}>
            <Spin />
            <div style={{ marginTop: 12, color: "#64748b", fontSize: 13 }}>正在统计领星快照与重名情况…</div>
          </div>
        )}

        {lxPreviewError && (
          <Alert
            type="error"
            showIcon
            message="预览加载失败"
            description={lxPreviewError}
            action={<Button size="small" onClick={() => void loadLingxingPreview()}>重试</Button>}
          />
        )}

        {!lxPreviewLoading && !lxPreviewError && lxPreview && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <Descriptions column={2} size="small" bordered>
              <Descriptions.Item label="领星在售 offer">{lxPreview.on_sale_offers}</Descriptions.Item>
              <Descriptions.Item label="无中文名跳过">{lxPreview.empty_name_offers}</Descriptions.Item>
              <Descriptions.Item label="折叠后中文品名">{lxPreview.distinct_names}</Descriptions.Item>
              <Descriptions.Item label="已存在品名跳过">
                {lxPreview.skipped_existing_names}（{lxPreview.skipped_existing_offers} offer）
              </Descriptions.Item>
              <Descriptions.Item label="本次待新增">
                <Text strong type={lxPreview.new_names > 0 ? "success" : undefined}>
                  {lxPreview.new_names} 个品名 / {lxPreview.new_offers} offer
                </Text>
              </Descriptions.Item>
              <Descriptions.Item label="可关联产品编码">
                精确 {lxPreview.product_exact_match}；LIKE {lxPreview.product_like_fallback_match}
              </Descriptions.Item>
              <Descriptions.Item label="无匹配将新建产品" span={2}>
                <Text type={lxPreview.product_would_create > 0 ? "warning" : undefined}>
                  {lxPreview.product_would_create} 个
                </Text>
              </Descriptions.Item>
            </Descriptions>

            <Checkbox
              checked={lxCreateProducts}
              disabled={lxRunning || !!lxResult}
              onChange={(e) => setLxCreateProducts(e.target.checked)}
            >
              未匹配到产品管理商品时自动新建成品（仍先做精确/LIKE 同名匹配，避免产生同名产品）
            </Checkbox>

            {lxPreview.product_would_create > 0 && (
              <Alert
                type="warning"
                showIcon
                message={`以下 ${lxPreview.product_would_create} 个品名无精确/LIKE 匹配，将新建产品（最多展示 30 个）`}
                description={
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, maxHeight: 110, overflowY: "auto" }}>
                    {(lxPreview.would_create_names_sample || []).map((name) => (
                      <Tag key={name} color="orange">{name}</Tag>
                    ))}
                  </div>
                }
              />
            )}

            {lxPreview.new_names > 0 && (
              <div>
                <Text type="secondary" style={{ fontSize: 12 }}>待新增品名样本（最多 30 个）</Text>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6, maxHeight: 130, overflowY: "auto" }}>
                  {(lxPreview.new_names_sample || []).map((name) => (
                    <Tag key={name}>{name}</Tag>
                  ))}
                </div>
              </div>
            )}

            {lxPreview.new_names === 0 && (
              <Alert
                type="success"
                showIcon
                message="没有待新增品名"
                description="当前领星在售商品的中文名均已存在于开发机器人；重复执行导入不会产生重复记录。"
              />
            )}
          </div>
        )}

        {lxRunning && (
          <div style={{ marginTop: 14 }}>
            <div style={{ marginBottom: 8, fontSize: 13, color: "#334155" }}>
              正在写入 {lxJob?.processed ?? 0}/{lxJob?.total || lxPreview?.new_names || 0}；
              已新增 {lxJob?.inserted ?? 0}，关联 {lxJob?.product_linked ?? 0}，
              新建产品 {lxJob?.product_created ?? 0}，失败 {lxJob?.failed ?? 0}
            </div>
            <Progress
              percent={
                (lxJob?.total || lxPreview?.new_names || 0) > 0
                  ? Math.min(100, Math.round(((lxJob?.processed ?? 0) / (lxJob?.total || lxPreview!.new_names)) * 100))
                  : 0
              }
              status="active"
            />
            <div style={{ marginTop: 6, fontSize: 12, color: "#64748b" }}>每 50 条提交一次，任务在后端线程执行，请勿重复点击。</div>
          </div>
        )}

        {!lxRunning && lxJob?.status === "error" && (
          <Alert style={{ marginTop: 12 }} type="error" showIcon message="导入失败" description={lxJob.error} />
        )}

        {lxResult && (
          <Alert
            style={{ marginTop: 12 }}
            type={lxResult.failed > 0 ? "warning" : "success"}
            showIcon
            message="导入完成"
            description={
              <div style={{ fontSize: 13 }}>
                <div>新增开发机器人记录：<b>{lxResult.inserted}</b>；关联产品编码：<b>{lxResult.product_linked}</b>；新建产品：<b>{lxResult.product_created}</b>；失败：<b>{lxResult.failed}</b>。</div>
                {lxResult.failed_names.length > 0 && (
                  <div style={{ marginTop: 8, maxHeight: 120, overflowY: "auto", color: "#b91c1c" }}>
                    {lxResult.failed_names.map((name, i) => <div key={`${name}-${i}`}>· {name}</div>)}
                  </div>
                )}
              </div>
            }
          />
        )}
      </Modal>
    </div>
  );
};

export default ProductDevelopmentBot;
