import React from "react";
import { Button, Empty, Input, Popover } from "antd";
import { ChevronDown, Search, X } from "lucide-react";
import { storesApi, storeGroupsApi } from "../api";
import "./StoreGroupPicker.css";

/**
 * 开发机器人「关联店铺」单选面板（每行选择一个具体店铺，多行可添加多个店铺）。
 *
 * 样式与库存机器人「筛选店铺」一致：左侧分类（地区大区 + 沃尔玛 / 海外仓 / TSA / 其他），
 * 右侧为该分类下来源于「店铺管理」的具体店铺名，支持搜索；点击店铺即选中并关闭弹层，
 * 触发器上直接显示当前选中的店铺名，可点 X 清除。
 *
 * 表单值为店铺名字符串 string；未加入店铺分组的店铺不出现在选项中（无法生成补货单）。
 * 历史数据里若存的是旧版店铺分组名 / 已删除店铺 / 未分组店铺，会归入「已选历史项」分类，
 * 保证回填可见、可清除，不会静默丢失。
 */

export interface StoreOption {
  id: number;
  name: string;
  platform?: string | null;
  site?: string | null;
  group_id?: number | null;
  group_name?: string | null;
  status?: string | null;
}

// 分组后缀（国家中文）→ SKU 国家英文缩写：
// 北美洲（美/加）与大洋洲（澳）统一使用 USA 开头；英=UK、欧=EU（德/法/意/西等欧洲站）
const GROUP_COUNTRY_CODE: Record<string, string> = {
  美: "USA",
  英: "UK",
  欧: "EU",
  加: "USA",
  澳: "USA",
};

// 店铺选择不提供的地区选项（按业务要求剔除）
const EXCLUDED_CONTINENTS = new Set(["亚洲", "中南美洲"]);

/**
 * 从店铺分组名解析 SKU 前缀，如「E美」→「USA-E」、「E英」→「UK-E」。
 * 仅识别「分组字母 + 美/英/欧/加/澳」的标准分组（A-G/N 系列）；
 * 沃尔玛、TSA全托、海外仓等特殊分组返回空串（SKU 可手动填写）。
 */
export const skuPrefixFromGroupName = (groupName?: string | null): string => {
  const g = (groupName || "").trim();
  const m = g.match(/^([A-Z])\s*([美英欧加澳])$/);
  if (m) return `${GROUP_COUNTRY_CODE[m[2]]}-${m[1]}`;
  // 沃尔玛分组（如 沃尔玛G）：沃尔玛为北美美国站点，统一 USA 开头
  const wm = g.match(/^沃尔玛\s*([A-Z])$/);
  if (wm) return `USA-${wm[1]}`;
  return "";
};

interface PickerItem {
  value: string;
  label: string;
  tags: string[];
}

interface PickerGroup {
  label: string;
  items: PickerItem[];
}

export const HAS_VARIANT_OPTIONS = [
  { label: "有变体", value: "有变体" },
  { label: "无变体", value: "无变体" },
];

// 与库存机器人保持一致的站点代码 -> 中文国家名
const SITE_CODE_TO_COUNTRY: Record<string, string> = {
  US: "美国",
  USA: "美国",
  UK: "英国",
  GB: "英国",
  DE: "德国",
  FR: "法国",
  IT: "意大利",
  ES: "西班牙",
  JP: "日本",
  CA: "加拿大",
  MX: "墨西哥",
  AU: "澳大利亚",
  NL: "荷兰",
  SE: "瑞典",
  PL: "波兰",
  BE: "比利时",
  IE: "爱尔兰",
  AT: "奥地利",
  TR: "土耳其",
  SG: "新加坡",
  AE: "阿联酋",
  SA: "沙特阿拉伯",
  EG: "埃及",
  IN: "印度",
  BR: "巴西",
};

// 中文国家名 -> 大区
const COUNTRY_TO_CONTINENT: Record<string, string> = {
  英国: "欧洲",
  德国: "欧洲",
  法国: "欧洲",
  意大利: "欧洲",
  西班牙: "欧洲",
  荷兰: "欧洲",
  瑞典: "欧洲",
  波兰: "欧洲",
  比利时: "欧洲",
  爱尔兰: "欧洲",
  奥地利: "欧洲",
  土耳其: "欧洲",
  美国: "北美洲",
  加拿大: "北美洲",
  墨西哥: "北美洲",
  日本: "亚洲",
  新加坡: "亚洲",
  印度: "亚洲",
  阿联酋: "亚洲",
  巴西: "中南美洲",
  澳大利亚: "大洋洲",
  沙特阿拉伯: "中东",
  埃及: "中东",
};

const CONTINENT_ORDER = ["欧洲", "北美洲", "大洋洲", "中东"];
const SPECIAL_ORDER = ["沃尔玛", "海外仓", "TSA"];
const LEGACY_GROUP_LABEL = "已选历史项";

const siteToCountry = (site?: string | null): string => {
  const raw = (site || "").trim();
  if (!raw) return "";
  return SITE_CODE_TO_COUNTRY[raw.toUpperCase()] || raw;
};

const continentOfCountry = (country: string): string => {
  if (!country) return "";
  for (const key of Object.keys(COUNTRY_TO_CONTINENT)) {
    if (country.includes(key)) return COUNTRY_TO_CONTINENT[key];
  }
  return "";
};

// 从店铺名（如 JeVenis-US / LaVenty-EU-DE）识别大区，作为 site 缺失时的兜底
const regionFromStoreName = (name: string): string => {
  for (const [code, country] of Object.entries(SITE_CODE_TO_COUNTRY)) {
    if (name.includes(`-${code}`) || name.includes(`-${country}`)) {
      return continentOfCountry(country);
    }
  }
  for (const country of Object.keys(COUNTRY_TO_CONTINENT)) {
    if (name.includes(country)) return COUNTRY_TO_CONTINENT[country];
  }
  return "";
};

/**
 * 仅允许选择「已加入店铺分组」的店铺：
 * 补货单必须挂载 store_group_id，未分组店铺无法生成补货单，因此直接从选项中剔除。
 * （/stores/all 用 group_id/group_name 判定；/store-groups/tree 补入的店铺带 group_name。）
 */
const isGroupedStore = (s: StoreOption): boolean =>
  (s.group_id !== null && s.group_id !== undefined) || !!(s.group_name || "").trim();

/**
 * 分类规则（仅针对已分组店铺）：
 * 1. 店铺分组名为「海外仓」/ 含 TSA / 以「沃尔玛」开头（或平台为 walmart）→ 对应固定分类；
 * 2. 其余按 site 站点（其次店铺名）归入地区大区；
 * 3. 识别不出站点的归入「其他」。
 */
const classifyStore = (s: StoreOption): string => {
  const groupName = (s.group_name || "").trim();
  const platform = (s.platform || "").trim().toLowerCase();
  if (groupName === "海外仓") return "海外仓";
  if (/TSA/i.test(groupName)) return "TSA";
  if (groupName.startsWith("沃尔玛") || platform === "walmart") return "沃尔玛";
  const region =
    continentOfCountry(siteToCountry(s.site)) || regionFromStoreName((s.name || "").trim());
  return region || "其他";
};

const buildGroups = (stores: StoreOption[], selected: string[]): PickerGroup[] => {
  const buckets = new Map<string, Map<string, PickerItem>>();
  const ensure = (label: string): Map<string, PickerItem> => {
    let g = buckets.get(label);
    if (!g) {
      g = new Map<string, PickerItem>();
      buckets.set(label, g);
    }
    return g;
  };

  stores.forEach((s) => {
    const name = (s.name || "").trim();
    if (!name) return;
    // 未加入任何店铺分组的店铺不出现在选择项中（无法生成补货单）
    if (!isGroupedStore(s)) return;
    const label = classifyStore(s);
    // 亚洲 / 中南美洲不提供选择
    if (EXCLUDED_CONTINENTS.has(label)) return;
    const items = ensure(label);
    const tags = [
      [s.platform, s.site].map((x) => (x || "").trim()).filter(Boolean).join(" / "),
      (s.group_name || "").trim(),
    ].filter(Boolean);
    const existed = items.get(name);
    if (existed) {
      tags.forEach((t) => {
        if (!existed.tags.includes(t)) existed.tags.push(t);
      });
    } else {
      items.set(name, { value: name, label: name, tags });
    }
  });

  const result: PickerGroup[] = [];
  const flush = (label: string) => {
    const g = buckets.get(label);
    if (g && g.size > 0) {
      result.push({ label, items: Array.from(g.values()) });
      buckets.delete(label);
    }
  };

  CONTINENT_ORDER.forEach(flush);
  SPECIAL_ORDER.forEach(flush);
  // 剩余分类（正常只有「其他」）
  Array.from(buckets.keys()).forEach(flush);

  // 已选但不在可选分组中的值：旧版保存的店铺分组名、已删除店铺，或已被剔除的未分组店铺
  const known = new Set<string>();
  result.forEach((g) => g.items.forEach((it) => known.add(it.value)));
  const ungroupedNames = new Set<string>();
  stores.forEach((s) => {
    const n = (s.name || "").trim();
    if (n && !isGroupedStore(s)) ungroupedNames.add(n);
  });
  const legacy = Array.from(new Set((selected || []).map((v) => (v || "").trim()).filter(Boolean))).filter(
    (v) => !known.has(v),
  );
  if (legacy.length > 0) {
    result.push({
      label: LEGACY_GROUP_LABEL,
      items: legacy.map((v) => ({
        value: v,
        label: v,
        tags: [ungroupedNames.has(v) ? "未分组店铺 · 不能生成补货单" : "历史分组/店铺"],
      })),
    });
  }
  return result;
};

// 多个选择框实例共享同一份 /stores/all 数据（模块级缓存，避免每行各发一次请求）
let cachedStores: StoreOption[] | null = null;
let inflight: Promise<StoreOption[]> | null = null;

export const fetchAllStores = (): Promise<StoreOption[]> => {
  if (cachedStores) return Promise.resolve(cachedStores);
  if (inflight) return inflight;
  inflight = Promise.all([
    // 全量店铺（含未分组店铺，带 platform/site/group_name；非管理员按 user_stores 过滤）
    storesApi.getAll().catch(() => null),
    // 分组→店铺树（租户内全部分组店铺，保持与旧版分组选择器一致的可见范围）
    storeGroupsApi.getTree().catch(() => null),
  ]).then(([storeRes, treeRes]) => {
    const byId = new Map<number, StoreOption>();
    const rich = ((storeRes as any)?.data?.data || []) as StoreOption[];
    rich.forEach((s) => {
      if (s && s.id != null) byId.set(s.id, s);
    });
    const groups = ((treeRes as any)?.data?.data?.groups || []) as Array<{
      id?: number;
      name: string;
      rule_type?: string | null;
      stores?: Array<{ id: number; name: string; site?: string | null }>;
    }>;
    groups.forEach((g) => {
      // 动态分组（全部 Amazon 店铺）不是店铺归属分组，不参与选择器分组
      if (g.rule_type === 'all_amazon') return;
      (g.stores || []).forEach((s) => {
        const existing = byId.get(s.id);
        if (existing) {
          // 富数据缺分组信息时，用分组树补全，避免已分组店被误判为未分组
          if (!(existing.group_name || "").trim()) existing.group_name = g.name;
          if (existing.group_id == null && g.id != null) existing.group_id = g.id;
        } else {
          byId.set(s.id, {
            id: s.id,
            name: s.name,
            site: s.site ?? null,
            group_id: g.id ?? null,
            group_name: g.name,
          });
        }
      });
    });
    const list = Array.from(byId.values());
    cachedStores = list;
    return list;
  });
  inflight.catch(() => {
    inflight = null;
  });
  return inflight;
};

export interface StoreGroupPickerProps {
  /** antd Form.Item 注入：选中的店铺名（单选；兼容旧版 string[] 取第一个） */
  value?: string | string[] | null;
  /** antd Form.Item 注入：值变更回调 */
  onChange?: (value?: string) => void;
  placeholder?: string;
  disabled?: boolean;
  id?: string;
}

const normalizeValue = (value: string | string[] | null | undefined): string => {
  if (Array.isArray(value)) return (value.find((v) => (v || "").trim()) || "").trim();
  return (value || "").trim();
};

const StoreGroupPicker: React.FC<StoreGroupPickerProps> = ({
  value,
  onChange,
  placeholder = "选择店铺",
  disabled = false,
  id,
}) => {
  const currentValue = normalizeValue(value);
  const [open, setOpen] = React.useState(false);
  const [stores, setStores] = React.useState<StoreOption[]>(cachedStores || []);
  const [activeGroup, setActiveGroup] = React.useState<string>("");
  const [keyword, setKeyword] = React.useState("");

  const groups = React.useMemo(
    () => buildGroups(stores, currentValue ? [currentValue] : []),
    [stores, currentValue],
  );

  // 定位当前选中店铺所在分类；无选中时取第一个非空分类
  const locateSelectedGroup = React.useCallback(
    (list: PickerGroup[]): string => {
      if (currentValue) {
        const owner = list.find((g) => g.items.some((it) => it.value === currentValue));
        if (owner) return owner.label;
      }
      return list.find((g) => g.items.length > 0)?.label ?? list[0]?.label ?? "";
    },
    [currentValue],
  );

  React.useEffect(() => {
    if (!open) return;
    let alive = true;
    fetchAllStores()
      .then((d) => {
        if (!alive) return;
        setStores(d);
        // 列表异步加载完成后，若当前停留在「已选历史项」而选中店实际存在于真实分类，切过去
        setActiveGroup((prev) => {
          const gs = buildGroups(d, currentValue ? [currentValue] : []);
          if (prev && gs.some((g) => g.label === prev)) {
            if (prev === LEGACY_GROUP_LABEL && currentValue) {
              const owner = gs.find((g) => g.items.some((it) => it.value === currentValue));
              if (owner && owner.label !== LEGACY_GROUP_LABEL) return owner.label;
            }
            return prev;
          }
          return locateSelectedGroup(gs);
        });
      })
      .catch(() => {
        /* 店铺列表加载失败时弹层仍可展示已选历史项 */
      });
    return () => {
      alive = false;
    };
  }, [open, currentValue, locateSelectedGroup]);

  const handleOpenChange = (next: boolean) => {
    if (next) {
      setKeyword("");
      setActiveGroup(locateSelectedGroup(groups));
    }
    setOpen(next);
  };

  const currentGroup = groups.find((g) => g.label === activeGroup) ?? groups[0];
  const kw = keyword.trim().toLowerCase();
  const filteredItems = (currentGroup?.items ?? []).filter(
    (it) =>
      it.label.toLowerCase().includes(kw) ||
      it.tags.some((t) => t.toLowerCase().includes(kw)),
  );

  // 单选：点击店铺立即生效并关闭弹层
  const chooseItem = (v: string) => {
    onChange?.(v);
    setOpen(false);
  };

  const clearValue = (e: React.MouseEvent | React.KeyboardEvent) => {
    e.stopPropagation();
    e.preventDefault();
    onChange?.(undefined);
  };

  const content = (
    <div className="sgp-pop">
      <div className="sgp-left">
        {groups.map((g) => (
          <div
            key={g.label}
            className={`sgp-group${g.label === (currentGroup?.label ?? "") ? " active" : ""}`}
            onClick={() => {
              setActiveGroup(g.label);
              setKeyword("");
            }}
          >
            <span className="sgp-group-name">{g.label}</span>
            <span className="sgp-group-count">{g.items.length}</span>
          </div>
        ))}
      </div>
      <div className="sgp-right">
        <Input
          size="small"
          allowClear
          prefix={<Search size={13} color="#bbb" />}
          placeholder={`搜索${currentGroup?.label || "店铺"}`}
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
        />
        <div className="sgp-items">
          {filteredItems.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无匹配店铺" style={{ marginTop: 20, marginBottom: 8 }} />
          ) : (
            filteredItems.map((it) => {
              const checked = currentValue === it.value;
              return (
                <div
                  key={it.value}
                  className={`sgp-item${checked ? " selected" : ""}`}
                  onClick={() => chooseItem(it.value)}
                  title={it.tags.length > 0 ? `${it.label}（${it.tags.join(" · ")}）` : it.label}
                >
                  <span className="sgp-radio">{checked ? <span className="sgp-radio-dot" /> : null}</span>
                  <span className="sgp-item-body">
                    <span className="sgp-item-label">{it.label}</span>
                    {it.tags.length > 0 ? <span className="sgp-item-tags">{it.tags.join(" · ")}</span> : null}
                  </span>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );

  return (
    <Popover
      content={content}
      trigger="click"
      open={open}
      onOpenChange={handleOpenChange}
      placement="bottomLeft"
      zIndex={1100}
    >
      <Button
        id={id}
        disabled={disabled}
        className={`sgp-trigger${currentValue ? " has-value" : ""}`}
        title={currentValue || undefined}
      >
        <span className="sgp-trigger-text">{currentValue || placeholder}</span>
        {currentValue ? (
          <X
            size={14}
            className="sgp-clear"
            aria-label="清除店铺"
            onMouseDown={(e) => e.stopPropagation()}
            onClick={clearValue}
          />
        ) : (
          <ChevronDown size={14} color="#999" />
        )}
      </Button>
    </Popover>
  );
};

export default StoreGroupPicker;
