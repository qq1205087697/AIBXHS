import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Divider,
  Empty,
  Input,
  Modal,
  Pagination,
  Select,
  Skeleton,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
  message,
} from "antd";
import { ReloadOutlined, SearchOutlined } from "@ant-design/icons";
import { gradeApi, GradePoolItem, GradePoolResult, GradeRecomputeStatus } from "../api";
import { useAuth } from "../contexts/AuthContext";
import GradeBadge, {
  GRADE_LABEL,
  GRADE_MAIN_COLOR,
  GRADE_ORDER,
} from "../components/GradeBadge";

const { Text } = Typography;

/** 分页条数：常见档位 + 本地记忆（同一浏览器下次进入沿用上次选择） */
const PAGE_SIZE_KEY = "grade_pool_page_size";
const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];
const DEFAULT_PAGE_SIZE = 20;

const SOURCE_LABEL: Record<string, string> = {
  product_sales: "自然月精确",
  fallback_30d: "按30天销量折算",
  no_data: "无销量记录",
  eu_group: "欧洲四国合计",
};

/** 欧洲四国简称（合并行紧凑展示，全称放 tooltip） */
const EU_SHORT: Record<string, string> = {
  德国: "德",
  法国: "法",
  意大利: "意",
  西班牙: "西",
};

/** 各档运营语义短名 */
const GRADE_SHORT: Record<string, string> = {
  S: "爆款",
  A: "热销",
  B: "稳定动销",
  C: "缓慢动销",
  E: "微量动销",
  D: "新品保护",
};
const GRADE_RANGE: Record<string, string> = {
  S: "月销 301+",
  A: "101 ~ 300",
  B: "31 ~ 100",
  C: "11 ~ 30",
  E: "0 ~ 10",
  D: "新品 ≤10",
};

/**
 * 首次进入的加载视觉：与页面真实结构逐块同构（分布带 / 六档统计卡 / 筛选栏 / 明细表），
 * 数据回来时是「就地填充」而不是「白屏 → 整块弹出」，避免高度跳动。
 * 第二次以后的筛选、翻页、刷新走表格自带 loading，不重复整页骨架。
 */
const PoolSkeleton: React.FC = () => {
  const COLS = [64, 120, 108, 84, 110, 240, 200, 88, 120];
  return (
    <div aria-busy="true" aria-live="polite">
      {/* 分布带 */}
      <div style={{ margin: "20px 0 14px" }}>
        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
          <Skeleton.Input active size="small" style={{ width: 80, height: 14 }} />
          <Skeleton.Input active size="small" style={{ width: 68, height: 14 }} />
        </div>
        <Skeleton.Input active size="small" style={{ width: "100%", height: 10 }} />
      </div>

      {/* 六档统计卡 */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(6, 1fr)", gap: 10 }}>
        {GRADE_ORDER.map((g) => (
          <div
            key={g}
            style={{
              padding: "12px 14px 10px",
              borderRadius: 10,
              border: "1.5px solid #f0f0f0",
              background: "#fafafa",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Skeleton.Avatar active size={22} shape="square" />
              <Skeleton.Input active size="small" style={{ width: 48, height: 12 }} />
              <Skeleton.Input
                active
                size="small"
                style={{ width: 46, height: 10, marginLeft: "auto" }}
              />
            </div>
            <div style={{ marginTop: 10, display: "flex", alignItems: "baseline", gap: 6 }}>
              <Skeleton.Input active size="small" style={{ width: 58, height: 22 }} />
              <Skeleton.Input active size="small" style={{ width: 34, height: 12 }} />
            </div>
          </div>
        ))}
      </div>

      <Divider style={{ margin: "16px 0 12px" }} />

      {/* 筛选栏 */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
        <Skeleton.Input active size="small" style={{ width: 220, height: 32 }} />
        <Skeleton.Input active size="small" style={{ width: 190, height: 32 }} />
        <Skeleton.Input active size="small" style={{ width: 190, height: 32 }} />
        <Skeleton.Input active size="small" style={{ width: 150, height: 32 }} />
      </div>

      {/* 明细表 */}
      <div style={{ border: "1px solid #f0f0f0", borderRadius: 8, overflow: "hidden" }}>
        <div
          style={{
            display: "flex",
            gap: 16,
            padding: "10px 12px",
            background: "#fafafa",
            borderBottom: "1px solid #f0f0f0",
          }}
        >
          {COLS.map((w, i) => (
            <Skeleton.Input key={i} active size="small" style={{ width: w, height: 12 }} />
          ))}
        </div>
        {Array.from({ length: 8 }).map((_, r) => (
          <div
            key={r}
            style={{
              display: "flex",
              alignItems: "center",
              gap: 16,
              padding: "13px 12px",
              borderTop: r === 0 ? "none" : "1px solid #f5f5f5",
            }}
          >
            {COLS.map((w, i) => (
              <Skeleton.Input
                key={i}
                active
                size="small"
                style={{
                  // 宽度做轻微抖动，视觉上更像真实表格的参差文本
                  width: Math.round(w * (0.68 + ((r * 3 + i) % 4) * 0.1)),
                  minWidth: 24,
                  height: 12,
                }}
              />
            ))}
          </div>
        ))}
      </div>

      <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 12 }}>
        <Skeleton.Input active size="small" style={{ width: 260, height: 32 }} />
      </div>
    </div>
  );
};


const PrevDelta: React.FC<{ item: GradePoolItem }> = ({ item }) => {
  const rank: Record<string, number> = { S: 6, A: 5, B: 4, C: 3, E: 2, D: 1 };
  if (!item.grade) return <span style={{ color: "#bbb" }}>-</span>;
  if (!item.prev_grade) {
    // 合并行（德法意西合计）没有上期合计口径 → 显示「—」而不是「新」
    return item.is_group
      ? <span style={{ color: "#bbb" }}>—</span>
      : <Tag color="geekblue">新</Tag>;
  }
  const delta = rank[item.grade] - rank[item.prev_grade];
  if (delta === 0) return <span style={{ color: "#bbb" }}>—</span>;
  return delta > 0 ? <Tag color="green">↑{delta}</Tag> : <Tag color="red">↓{-delta}</Tag>;
};

const GradePool: React.FC = () => {
  const { isAdmin } = useAuth();
  const [data, setData] = useState<GradePoolResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [gradeFilter, setGradeFilter] = useState<string[]>([]);
  const [accountFilter, setAccountFilter] = useState<string[]>([]);
  const [countryFilter, setCountryFilter] = useState<string[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(() => {
    const saved = Number(localStorage.getItem(PAGE_SIZE_KEY));
    return PAGE_SIZE_OPTIONS.includes(saved) ? saved : DEFAULT_PAGE_SIZE;
  });
  const [sortField, setSortField] = useState<string | undefined>("grade");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("desc");
  const [recomputing, setRecomputing] = useState(false);
  const [recomputeStep, setRecomputeStep] = useState("");
  const searchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const gradeParam = gradeFilter.join(",");
  const hasFilter =
    gradeFilter.length > 0 || accountFilter.length > 0 || countryFilter.length > 0 || !!keyword;

  const fetchPool = useCallback(
    (silent = false) => {
      if (!silent) setLoading(true);
      return gradeApi
        .getPool({
          keyword: keyword || undefined,
          grade: gradeParam || undefined,
          account: accountFilter.length ? accountFilter : undefined,
          country: countryFilter.length ? countryFilter : undefined,
          holiday_filter: "all",
          sort_field: sortField,
          sort_order: sortOrder,
          page,
          page_size: pageSize,
        })
        .then((res) => setData(res.data))
        .catch((err: any) => {
          if (!silent) message.error(err?.response?.data?.detail || "获取等级池失败");
        })
        .finally(() => {
          if (!silent) setLoading(false);
        });
    },
    [keyword, gradeParam, accountFilter, countryFilter, page, pageSize, sortField, sortOrder],
  );

  useEffect(() => {
    fetchPool();
  }, [fetchPool]);

  // 筛选/分页可能变化：轮询完成时通过 ref 取最新 fetchPool，避免旧闭包刷新错数据
  const fetchPoolRef = useRef(fetchPool);
  useEffect(() => {
    fetchPoolRef.current = fetchPool;
  }, [fetchPool]);

  // 进入页面时若已有后台重算在跑（其他管理员已点击 / 刷新页面），自动接入进度轮询
  useEffect(() => {
    let active = true;
    gradeApi
      .getRecomputeStatus()
      .then((res) => {
        const st: GradeRecomputeStatus = res.data || {};
        if (active && st.is_running) {
          setRecomputeStep(st.step || "后台重算中…");
          setRecomputing(true);
        }
      })
      .catch(() => {
        // 状态接口异常不影响等级池正常浏览
      });
    return () => {
      active = false;
    };
  }, []);

  // 重算进行中：轮询状态直到完成/失败；完成后静默刷新列表并提示
  useEffect(() => {
    if (!recomputing) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const tick = async () => {
      try {
        const res = await gradeApi.getRecomputeStatus();
        if (cancelled) return;
        const st: GradeRecomputeStatus = res.data || {};
        if (st.is_running) {
          if (st.step) setRecomputeStep(st.step);
          timer = setTimeout(tick, 1500);
          return;
        }
        setRecomputing(false);
        setRecomputeStep("");
        if (st.error) {
          message.error(`等级池重算失败：${st.error}`);
          return;
        }
        const result = st.result || {};
        if (result.ok) {
          message.success(
            `等级池重算完成：${result.rows ?? 0} 行，耗时 ${Math.round((result.elapsed_ms || 0) / 1000)} 秒`,
          );
          await fetchPoolRef.current(true);
        } else if (result.error) {
          message.error(`等级池重算失败：${result.error}`);
        }
      } catch {
        // 网络抖动/接口临时失败不中断轮询
        if (!cancelled) timer = setTimeout(tick, 3000);
      }
    };

    timer = setTimeout(tick, 800);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [recomputing]);

  // 筛选候选一律来自等级池接口（池口径：可见范围 + 排除父行/排除国家），
  // 不再拉库存全量表 —— 避免下拉里出现池中并不存在的国家（巴西/墨西哥/欧洲小国等）。
  const countryOptions = (data?.countries || []).map((c) => ({ value: c, label: c }));
  const accountOptions = (data?.accounts || []).map((a) => ({ value: a, label: a }));

  const handleRecompute = () => {
    if (recomputing) return;
    Modal.confirm({
      title: "手动重算等级池",
      content:
        "将按上月销量在后台重新计算全部产品等级（约 30 秒），期间可继续操作页面，完成后自动刷新。确定执行？",
      okText: "开始重算",
      cancelText: "取消",
      centered: true,
      onOk: async () => {
        try {
          const res = await gradeApi.recompute();
          const r = res.data || {};
          if (r.started) {
            message.info("已提交后台重算，完成后自动刷新");
            setRecomputeStep(r.status?.step || "任务已提交，等待后台执行…");
            setRecomputing(true);
          } else if (r.reason === "running") {
            // 多人同时点击/其他管理员已在重算：不重复触发，直接接入同一任务的进度轮询
            message.info("已有重算任务在后台运行中，已接入进度");
            setRecomputeStep(r.status?.step || "后台重算中…");
            setRecomputing(true);
          } else {
            message.error(r.message || "启动重算失败");
          }
        } catch (err: any) {
          message.error(err?.response?.data?.detail || "启动重算失败");
        }
      },
    });
  };

  const clearFilters = () => {
    setGradeFilter([]);
    setAccountFilter([]);
    setCountryFilter([]);
    setKeyword("");
    setPage(1);
  };

  const period = data?.period;
  /** 首次进入（还没有任何数据）才用整页骨架；后续筛选/翻页走表格内 loading */
  const firstLoading = loading && !data;
  const dist = data?.distribution || {};
  const totalGrades = GRADE_ORDER.reduce((a, g) => a + (dist[g] || 0), 0);

  /** 分布堆叠带分段（按数量占比）：一档一段，D 整段统一紫色 */
  const segments = GRADE_ORDER.map((g) => ({
    g,
    key: g,
    grade: g,
    label: g,
    count: dist[g] || 0,
    pct: totalGrades ? ((dist[g] || 0) / totalGrades) * 100 : 0,
    color: GRADE_MAIN_COLOR[g],
  }));

  const columns = [
    {
      title: "等级",
      dataIndex: "grade",
      key: "grade",
      width: 72,
      sorter: true,
      sortOrder:
        sortField === "grade" ? (sortOrder === "asc" ? "ascend" : "descend") : undefined,
      render: (_: any, record: GradePoolItem) => (
        <GradeBadge grade={record.grade} isNew={record.is_new} />
      ),
    },
    {
      title: "上月销量（件）",
      dataIndex: "monthly_sales",
      key: "monthly_sales",
      width: 130,
      align: "right" as const,
      sorter: true,
      sortOrder:
        sortField === "monthly_sales"
          ? sortOrder === "asc"
            ? "ascend"
            : "descend"
          : undefined,
      render: (v: number | null | undefined, record: GradePoolItem) => {
        if (record.grade == null) return <span style={{ color: "#bbb" }}>-</span>;
        return v ?? 0;
      },
    },
    {
      title: "销量口径",
      dataIndex: "sales_source",
      key: "sales_source",
      width: 120,
      render: (v: string | null | undefined) =>
        v ? <Text type="secondary">{SOURCE_LABEL[v] || v}</Text> : "-",
    },
    {
      title: "上期变动",
      key: "prev",
      width: 90,
      render: (_: any, record: GradePoolItem) => <PrevDelta item={record} />,
    },
    { title: "ASIN", dataIndex: "asin", key: "asin", width: 120 },
    {
      title: "品名",
      dataIndex: "product_name",
      key: "product_name",
      ellipsis: true,
      render: (v: string | undefined) => v || "-",
    },
    { title: "店铺", dataIndex: "account", key: "account", width: 210, ellipsis: true,
      render: (v: string | undefined, record: GradePoolItem) =>
        v ? (
          <Tooltip title={record.is_group ? `合并店铺：${v}` : v}>
            <span>{v}</span>
          </Tooltip>
        ) : "-",
    },
    {
      title: "国家",
      dataIndex: "country",
      key: "country",
      width: 128,
      ellipsis: { showTitle: false },
      render: (v: string | undefined, record: GradePoolItem) => {
        if (!v) return "-";
        if (record.is_group) {
          // 合并行：只显示「合计 德法意西」短标，完整四国放 hover ——
          // 四国全称会把列撑到遮挡右侧「计算时间」
          const short = (record.group_countries || [])
            .map((c) => EU_SHORT[c] || c)
            .join("");
          return (
            <Tooltip title={`共享库存合计：${record.group_countries?.join("、") || v}`}>
              <span style={{ whiteSpace: "nowrap" }}>
                <Tag color="blue" style={{ marginRight: 4 }}>合计</Tag>
                {short}
              </span>
            </Tooltip>
          );
        }
        return (
          <Tooltip title={v}>
            <span>{v}</span>
          </Tooltip>
        );
      },
    },
    {
      title: "计算时间",
      dataIndex: "computed_at",
      key: "computed_at",
      width: 130,
      render: (v: string | null | undefined) =>
        v ? <Text type="secondary">{v}</Text> : "-",
    },
  ];

  return (
    <div style={{ height: "100%", overflow: "auto", padding: 16, boxSizing: "border-box" }}>
      <Card
        styles={{ body: { padding: "20px 24px" } }}
        style={{ borderRadius: 10 }}
        bordered={false}
      >
        {/* ===== 页头 ===== */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 12,
          }}
        >
          <div
            style={{
              width: 40,
              height: 40,
              borderRadius: 10,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              background: "linear-gradient(135deg, #FFF1B8 0%, #FFE58F 100%)",
              fontSize: 20,
              color: "#D48806",
              flexShrink: 0,
            }}
          >
            🏆
          </div>
          <div style={{ flex: 1, minWidth: 220 }}>
            <div style={{ fontSize: 18, fontWeight: 700, lineHeight: "24px" }}>
              产品月销量等级池
            </div>
            <div style={{ marginTop: 2 }}>
              {period ? (
                <Space size={6} wrap>
                  <Tag color="gold" style={{ marginRight: 0 }}>
                    数据期 {period}
                  </Tag>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    每月 3 号按上月销量自动更新 · S/A/B/C 按销量 · E 0~10 · D 新品保护
                  </Text>
                </Space>
              ) : (
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {firstLoading
                    ? "正在加载等级数据…"
                    : "等级池尚未生成 · 每月 3 号 06:30 自动生成"}
                </Text>
              )}
            </div>
          </div>
          <Space size={8}>
            {recomputing ? (
              <Text
                type="secondary"
                style={{
                  fontSize: 12,
                  maxWidth: 260,
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
                title={recomputeStep}
              >
                {recomputeStep || "后台重算中…"}
              </Text>
            ) : null}
            <Tooltip
              title={
                recomputing
                  ? recomputeStep || "后台重算进行中，完成后自动刷新"
                  : isAdmin
                    ? "按上月销量在后台重新计算全部等级（不阻塞页面）"
                    : "仅管理员可手动重算"
              }
            >
              <Button
                icon={<ReloadOutlined />}
                onClick={handleRecompute}
                loading={recomputing}
                disabled={!isAdmin}
              >
                {recomputing ? "重算中…" : "手动重算"}
              </Button>
            </Tooltip>
            <Button icon={<ReloadOutlined />} onClick={() => fetchPool()}>
              刷新
            </Button>
          </Space>
        </div>

        {firstLoading ? (
          <PoolSkeleton />
        ) : (
          <>
        {/* ===== 完整性告警 ===== */}
        {period && data?.integrity_warning ? (
          <Alert
            type="warning"
            showIcon
            style={{ marginTop: 12 }}
            message={data.integrity_warning}
          />
        ) : null}

        {/* ===== 分布堆叠带 ===== */}
        <div style={{ margin: "20px 0 14px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 6 }}>
            <Text strong style={{ fontSize: 13 }}>
              等级分布
            </Text>
            <Text type="secondary" style={{ fontSize: 12 }}>
              共 {totalGrades.toLocaleString()} 行
            </Text>
          </div>
          <Tooltip
            title={segments
              .filter((s) => s.count > 0)
              .map((s) => `${s.label}：${s.count.toLocaleString()}（${s.pct.toFixed(1)}%）`)
              .join("\n")}
          >
            <div
              style={{
                display: "flex",
                height: 10,
                borderRadius: 5,
                overflow: "hidden",
                background: "#f0f0f0",
                cursor: "default",
              }}
            >
              {segments.map(
                (s) =>
                  s.pct > 0 && (
                    <div
                      key={s.key}
                      style={{
                        width: `${s.pct}%`,
                        background: s.color,
                        opacity: s.grade === "E" ? 0.45 : 0.9,
                      }}
                    />
                  ),
              )}
            </div>
          </Tooltip>
        </div>

        {/* ===== 六档统计卡 ===== */}
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(6, 1fr)",
            gap: 10,
          }}
        >
          {GRADE_ORDER.map((g) => {
            const selected = gradeFilter.includes(g);
            const main = GRADE_MAIN_COLOR[g];
            const count = dist[g] || 0;
            const pct = totalGrades ? (count / totalGrades) * 100 : 0;
            const cardTitle =
              g === "D"
                ? `新品保护等级：创建 3 个月内无销量，或首单 3 个月内月销 1~10 件（0~10 不掉落 E） · 点击${selected ? "取消" : ""}筛选该档`
                : `${GRADE_LABEL[g]} · 点击${selected ? "取消" : ""}筛选该档`;
            return (
              <div
                key={g}
                onClick={() => {
                  setPage(1);
                  setGradeFilter((prev) =>
                    prev.includes(g) ? prev.filter((x) => x !== g) : [...prev, g],
                  );
                }}
                style={{
                  position: "relative",
                  padding: "12px 14px 10px",
                  borderRadius: 10,
                  cursor: "pointer",
                  border: `1.5px solid ${selected ? main : "#f0f0f0"}`,
                  background: selected ? `${main}0F` : "#fafafa",
                  transition: "all 0.18s ease",
                  overflow: "hidden",
                }}
                title={cardTitle}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <GradeBadge grade={g} />
                  <span
                    style={{
                      fontSize: 12,
                      color: selected ? main : "#8c8c8c",
                      fontWeight: selected ? 600 : 400,
                    }}
                  >
                    {GRADE_SHORT[g]}
                  </span>
                  <span style={{ fontSize: 11, color: "#bfbfbf", marginLeft: "auto" }}>
                    {GRADE_RANGE[g]}
                  </span>
                </div>
                <div style={{ marginTop: 8, display: "flex", alignItems: "baseline", gap: 6 }}>
                  <span style={{ fontSize: 22, fontWeight: 700, lineHeight: 1 }}>
                    {count.toLocaleString()}
                  </span>
                  <span style={{ fontSize: 12, color: "#8c8c8c" }}>
                    {pct.toFixed(1)}%
                  </span>
                </div>
                {/* 占比色条 */}
                <div
                  style={{
                    position: "absolute",
                    left: 0,
                    bottom: 0,
                    height: 3,
                    width: `${Math.max(pct, 2)}%`,
                    background: main,
                    opacity: 0.85,
                  }}
                />
              </div>
            );
          })}
        </div>

        <Divider style={{ margin: "16px 0 12px" }} />

        {/* ===== 筛选栏 ===== */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 10,
            marginBottom: 12,
          }}
        >
          <Input
            allowClear
            prefix={<SearchOutlined style={{ color: "#bbb" }} />}
            placeholder="搜索 ASIN / 品名"
            style={{ width: 220 }}
            value={keyword}
            onChange={(e) => {
              const v = e.target.value;
              setKeyword(v);
              if (searchTimerRef.current) clearTimeout(searchTimerRef.current);
              searchTimerRef.current = setTimeout(() => setPage(1), 300);
            }}
          />
          <Select
            mode="multiple"
            allowClear
            placeholder="等级"
            style={{ minWidth: 190 }}
            value={gradeFilter}
            options={GRADE_ORDER.map((g) => ({
              value: g,
              label: `${g} · ${GRADE_LABEL[g]}`,
            }))}
            onChange={(v) => {
              setPage(1);
              setGradeFilter(v);
            }}
          />
          <Select
            mode="multiple"
            allowClear
            maxTagCount={2}
            placeholder="店铺"
            style={{ minWidth: 190 }}
            value={accountFilter}
            options={accountOptions}
            onChange={(v) => {
              setPage(1);
              setAccountFilter(v);
            }}
          />
          <Select
            mode="multiple"
            allowClear
            maxTagCount={2}
            placeholder="国家"
            style={{ minWidth: 150 }}
            value={countryFilter}
            options={countryOptions}
            onChange={(v) => {
              setPage(1);
              setCountryFilter(v);
            }}
          />
          {hasFilter && (
            <Button type="link" size="small" onClick={clearFilters} style={{ padding: 0 }}>
              清除筛选
            </Button>
          )}
          <div style={{ flex: 1 }} />
          <Text type="secondary" style={{ fontSize: 12 }}>
            共 {data?.total?.toLocaleString() || 0} 行
          </Text>
        </div>

        {/* ===== 列表 ===== */}
        {!period ? (
          <Empty
            description="暂无等级数据：等级池尚未生成，等待每月 3 号自动生成或由管理员手动重算"
            style={{ padding: 48 }}
          />
        ) : (
          <>
            <Table
              size="small"
              rowKey={(r: GradePoolItem) => `${r.asin}-${r.account}`}
              columns={columns as never}
              dataSource={data?.items || []}
              loading={loading}
              pagination={false}
              onChange={(_p: unknown, _f: unknown, sorter: any) => {
                const s = Array.isArray(sorter) ? sorter[0] : sorter;
                if (s?.order) {
                  setSortField(s.field as string);
                  setSortOrder(s.order === "ascend" ? "asc" : "desc");
                } else {
                  setSortField(undefined);
                }
              }}
              scroll={{ x: 1100 }}
            />
            <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 12 }}>
              <Pagination
                current={page}
                pageSize={pageSize}
                total={data?.total || 0}
                showSizeChanger
                pageSizeOptions={PAGE_SIZE_OPTIONS.map(String)}
                showTotal={(t) => `共 ${t} 行`}
                onChange={(p, size) => {
                  const next = size || pageSize;
                  if (next !== pageSize) {
                    setPageSize(next);
                    try {
                      localStorage.setItem(PAGE_SIZE_KEY, String(next));
                    } catch {
                      /* 隐私模式下 localStorage 不可写，忽略即可 */
                    }
                    setPage(1); // 换条数回到第一页，避免落在越界页
                  } else {
                    setPage(p);
                  }
                }}
              />
            </div>
          </>
        )}
          </>
        )}
      </Card>
    </div>
  );
};

export default GradePool;
