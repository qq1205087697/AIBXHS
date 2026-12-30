import React, { useState, useEffect, useCallback } from 'react'
import {
  Card, Table, Button, Modal, Form, Input, Select, message, Space, Tag, Upload, Pagination, Tooltip,
} from 'antd'
import { PlusOutlined, SearchOutlined, FileTextOutlined, InboxOutlined, DownloadOutlined, DeleteOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import type { UploadFile } from 'antd/es/upload/interface'
import { suppliersApi, supplierDocumentsApi } from '../api'
import { useAuth } from '../contexts/AuthContext'
import { useResponsive } from '../hooks/useResponsive'

interface Supplier {
  id: number
  name: string
  contact_person: string
  contact_phone: string
}

interface SupplierDocument {
  id: number
  supplier_id: number
  supplier_name: string
  doc_type: string
  doc_type_label: string
  file_url: string
  file_name: string
  notes: string
  uploaded_by_name: string
  created_at: string
}

// 附件类型标签配色
const docTypeColorMap: Record<string, string> = {
  price_list: 'blue',
  tracking: 'cyan',
  tax: 'orange',
  receipt: 'green',
}

const docTypeOptions = [
  { label: '全部', value: '' },
  { label: '价格表', value: 'price_list' },
  { label: '轨迹表', value: 'tracking' },
  { label: '税金单', value: 'tax' },
  { label: '签收证明', value: 'receipt' },
]

const SupplierDocuments: React.FC = () => {
  const { hasPermission } = useAuth()
  const resp = useResponsive()
  const [documents, setDocuments] = useState<SupplierDocument[]>([])
  const [supplierOptions, setSupplierOptions] = useState<Supplier[]>([])
  const [loading, setLoading] = useState(false)
  const [supplierFilter, setSupplierFilter] = useState<number | undefined>(undefined)
  const [typeFilter, setTypeFilter] = useState<string | undefined>(undefined)
  const [searchText, setSearchText] = useState('')
  const [pagination, setPagination] = useState({ current: 1, pageSize: 20, total: 0 })

  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [fileList, setFileList] = useState<UploadFile[]>([])
  const [uploadForm] = Form.useForm()

  const fetchDocuments = useCallback(async () => {
    setLoading(true)
    try {
      const res = await supplierDocumentsApi.getList({
        supplier_id: supplierFilter,
        doc_type: typeFilter || undefined,
        search: searchText || undefined,
        page: pagination.current,
        page_size: pagination.pageSize,
      })
      setDocuments(res.data.data || [])
      if (res.data.total !== undefined) {
        setPagination((prev) => ({ ...prev, total: res.data.total }))
      }
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '获取供应商资料失败')
    } finally {
      setLoading(false)
    }
  }, [supplierFilter, typeFilter, searchText, pagination.current, pagination.pageSize])

  useEffect(() => {
    fetchDocuments()
  }, [fetchDocuments])

  useEffect(() => {
    suppliersApi
      .listAll()
      .then((res) => setSupplierOptions(res.data.data || []))
      .catch(() => message.error('获取供应商列表失败'))
  }, [])

  const openUploadModal = () => {
    uploadForm.resetFields()
    setFileList([])
    setUploadOpen(true)
  }

  const handleUploadSubmit = async () => {
    try {
      const values = await uploadForm.validateFields()
      const files = fileList.map((f) => f.originFileObj as File).filter(Boolean)
      if (files.length === 0) {
        message.warning('请选择要上传的文件')
        return
      }
      setUploading(true)
      let ok = 0
      const errors: string[] = []
      for (const file of files) {
        try {
          await supplierDocumentsApi.upload(values.supplier_id, values.doc_type, file, values.notes)
          ok += 1
        } catch (e: any) {
          errors.push(`${file.name}: ${e?.response?.data?.detail || '上传失败'}`)
        }
      }
      if (ok > 0) {
        message.success(`成功上传 ${ok} 个文件${errors.length ? `，失败 ${errors.length} 个` : ''}`)
      }
      if (errors.length && ok === 0) {
        message.error(errors[0])
      }
      setUploadOpen(false)
      setPagination((prev) => ({ ...prev, current: 1 }))
      fetchDocuments()
    } catch (err: any) {
      if (err?.errorFields) return
      message.error(err?.response?.data?.detail || '上传失败')
    } finally {
      setUploading(false)
    }
  }

  const handleDelete = (record: SupplierDocument) => {
    Modal.confirm({
      title: '删除附件',
      content: `确定要删除 ${record.supplier_name} 的「${record.doc_type_label}」附件（${record.file_name}）吗？`,
      okText: '确定',
      cancelText: '取消',
      onOk: async () => {
        try {
          await supplierDocumentsApi.delete(record.id)
          message.success('删除成功')
          fetchDocuments()
        } catch (err: any) {
          message.error(err?.response?.data?.detail || '删除失败')
        }
      },
    })
  }

  const columns: ColumnsType<SupplierDocument> = [
    { title: '供应商', dataIndex: 'supplier_name', key: 'supplier_name', width: 180 },
    {
      title: '附件类型',
      dataIndex: 'doc_type',
      key: 'doc_type',
      width: 110,
      render: (v: string, record) => (
        <Tag color={docTypeColorMap[v] || 'default'}>{record.doc_type_label}</Tag>
      ),
    },
    {
      title: '文件名',
      dataIndex: 'file_name',
      key: 'file_name',
      width: 260,
      ellipsis: true,
      render: (v: string, record) => (
        <Tooltip title={v}>
          <a href={record.file_url} target="_blank" rel="noreferrer">
            <FileTextOutlined style={{ marginRight: 6 }} />
            {v || '查看文件'}
          </a>
        </Tooltip>
      ),
    },
    { title: '备注', dataIndex: 'notes', key: 'notes', width: 200, ellipsis: true, render: (v: string) => v || '-' },
    { title: '上传人', dataIndex: 'uploaded_by_name', key: 'uploaded_by_name', width: 110, render: (v: string) => v || '-' },
    { title: '上传时间', dataIndex: 'created_at', key: 'created_at', width: 170 },
    {
      title: '操作',
      key: 'actions',
      width: 140,
      fixed: 'right',
      render: (_: any, record: SupplierDocument) => (
        <Space>
          <Button
            type="link"
            size="small"
            icon={<DownloadOutlined />}
            href={record.file_url}
            target="_blank"
          >
            下载
          </Button>
          {hasPermission('supplier_document:delete') && (
            <Button
              type="link"
              size="small"
              danger
              icon={<DeleteOutlined />}
              onClick={() => handleDelete(record)}
            >
              删除
            </Button>
          )}
        </Space>
      ),
    },
  ]

  return (
    <div style={{ padding: 24, height: '100%', display: 'flex', flexDirection: 'column' }}>
      <Card
        loading={loading}
        title={
          <Space wrap size="middle">
            <Select
              placeholder="供应商"
              allowClear
              showSearch
              optionFilterProp="label"
              style={{ width: 220 }}
              value={supplierFilter}
              onChange={(v) => {
                setSupplierFilter(v)
                setPagination((prev) => ({ ...prev, current: 1 }))
              }}
              options={supplierOptions.map((s) => ({ label: s.name, value: s.id }))}
            />
            <Select
              placeholder="附件类型"
              allowClear
              style={{ width: 140 }}
              value={typeFilter}
              onChange={(v) => {
                setTypeFilter(v)
                setPagination((prev) => ({ ...prev, current: 1 }))
              }}
              options={docTypeOptions}
            />
            <Input
              placeholder="搜索文件名 / 供应商 / 备注"
              prefix={<SearchOutlined />}
              allowClear
              style={{ width: 240 }}
              value={searchText}
              onChange={(e) => {
                setSearchText(e.target.value)
                setPagination((prev) => ({ ...prev, current: 1 }))
              }}
              onPressEnter={fetchDocuments}
            />
          </Space>
        }
        extra={
          hasPermission('supplier_document:upload') ? (
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={openUploadModal}
            >
              上传资料
            </Button>
          ) : null
        }
        style={{ flex: 1, display: 'flex', flexDirection: 'column', marginBottom: 16 }}
        styles={{ body: { flex: 1, padding: 16, display: 'flex', flexDirection: 'column', overflow: 'hidden' } }}
      >
        <Table
          dataSource={documents}
          columns={columns}
          rowKey="id"
          scroll={{ x: 1170 }}
          pagination={false}
        />
      </Card>
      <div style={{ display: 'flex', justifyContent: 'flex-end', paddingBottom: 8 }}>
        <Pagination
          current={pagination.current}
          pageSize={pagination.pageSize}
          total={pagination.total}
          showSizeChanger
          showQuickJumper
          showTotal={(total) => `共 ${total} 条`}
          onChange={(page, pageSize) =>
            setPagination((prev) => ({ ...prev, current: page, pageSize: pageSize || 20 }))
          }
        />
      </div>

      <Modal
        title="上传供应商资料"
        open={uploadOpen}
        onOk={handleUploadSubmit}
        onCancel={() => setUploadOpen(false)}
        confirmLoading={uploading}
        okText="上传"
        cancelText="取消"
        width={resp.isMobile ? '95vw' : 560}
        maskClosable={false}
      >
        <Form form={uploadForm} layout="vertical">
          <Form.Item
            name="supplier_id"
            label="供应商"
            rules={[{ required: true, message: '请选择供应商' }]}
          >
            <Select
              placeholder="请选择供应商"
              showSearch
              optionFilterProp="label"
              options={supplierOptions.map((s) => ({ label: s.name, value: s.id }))}
            />
          </Form.Item>
          <Form.Item
            name="doc_type"
            label="附件类型"
            rules={[{ required: true, message: '请选择附件类型' }]}
          >
            <Select
              placeholder="价格表 / 轨迹表 / 税金单 / 签收证明"
              options={docTypeOptions.filter((o) => o.value !== '')}
            />
          </Form.Item>
          <Form.Item label="文件（可多选）" required>
            <Upload.Dragger
              multiple
              fileList={fileList}
              beforeUpload={() => false}
              onChange={({ fileList: fl }) => setFileList(fl)}
              accept=".jpg,.jpeg,.png,.gif,.webp,.bmp,.pdf,.xlsx,.xls,.csv,.doc,.docx,.zip"
            >
              <p className="ant-upload-drag-icon">
                <InboxOutlined />
              </p>
              <p className="ant-upload-text">点击或拖拽文件到此处上传</p>
              <p className="ant-upload-hint" style={{ fontSize: 12 }}>
                支持图片 / PDF / Excel / Word / ZIP，单文件不超过 20MB
              </p>
            </Upload.Dragger>
          </Form.Item>
          <Form.Item name="notes" label="备注">
            <Input.TextArea rows={2} placeholder="备注（选填）" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}

export default SupplierDocuments
