import { useNavigate } from 'react-router-dom'
import { CopyOutlined, FileAddOutlined } from '@ant-design/icons'
import { Typography } from 'antd'

const { Text, Title } = Typography

// 场景卡片数据：仅「参考竞品写Listing」有落地页，其余暂不路由（点击无反应）
const SCENES = [
  {
    key: 'competitor',
    icon: <CopyOutlined style={{ fontSize: 20, color: '#7c3aed' }} />,
    title: '参考竞品写Listing',
    subtitle: '对标重构',
    description: '吸收爆款卖点，生成原创差异化文案',
    path: '/listing-generation',
  },
  {
    key: 'new-product',
    icon: <FileAddOutlined style={{ fontSize: 20, color: '#7c3aed' }} />,
    title: '创建新品Listing',
    subtitle: '新品创作',
    description: '从产品资料出发，生成标题、卖点与描述',
    path: '/listing-new-product',
  },
]

/**
 * Listing创作入口页：卡片式场景选择
 * - 参考竞品写Listing → 跳转现有生成页面
 * - 创建新品Listing → 暂未开放，点击无反应
 */
export default function ListingCreationHub() {
  const navigate = useNavigate()

  return (
    <div style={{ padding: 24, maxWidth: 820, margin: '0 auto' }}>
      {/* 顶部标题区（居中） */}
      <div style={{ textAlign: 'center', padding: '28px 0 8px' }}>
        <Title level={2} style={{ marginBottom: 8 }}>
          Listing 创作与上架
        </Title>
        <Text type="secondary">从产品资料到商品文案，选择一个场景开始</Text>
      </div>

      {/* 常用场景区头 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          margin: '28px 0 16px',
        }}
      >
        <Text strong style={{ fontSize: 15 }}>
          常用场景
        </Text>
        <Text type="secondary" style={{ fontSize: 13 }}>
          选择场景，填写资料即可开始
        </Text>
      </div>

      {/* 场景卡片网格：固定两列并排，卡片加大 */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
          gap: 20,
          maxWidth: 760,
          margin: '0 auto',
        }}
      >
        {SCENES.map((s) => (
          <div
            key={s.key}
            onClick={() => s.path && navigate(s.path)}
            style={{
              background: '#fff',
              border: '1px solid #f0f0f0',
              borderRadius: 12,
              padding: '26px 28px',
              cursor: s.path ? 'pointer' : 'default',
              transition: 'box-shadow 0.2s, transform 0.2s',
            }}
            onMouseEnter={(e) => {
              if (s.path) {
                e.currentTarget.style.boxShadow = '0 4px 16px rgba(0,0,0,0.08)'
                e.currentTarget.style.transform = 'translateY(-2px)'
              }
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.boxShadow = 'none'
              e.currentTarget.style.transform = 'none'
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 16 }}>
              <div
                style={{
                  width: 46,
                  height: 46,
                  borderRadius: 12,
                  background: '#f5f0ff',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  flexShrink: 0,
                }}
              >
                {s.icon}
              </div>
              <div>
                <Text strong style={{ fontSize: 16, display: 'block' }}>
                  {s.title}
                </Text>
                <Text type="secondary" style={{ fontSize: 13 }}>
                  {s.subtitle}
                </Text>
              </div>
            </div>
            <Text type="secondary" style={{ fontSize: 14, lineHeight: 1.7 }}>
              {s.description}
            </Text>
          </div>
        ))}
      </div>
    </div>
  )
}
