import React, { useRef, useState, useEffect } from 'react'
import { Button, Image, message } from 'antd'
import { DeleteOutlined, LoadingOutlined, PlusOutlined } from '@ant-design/icons'
import { uploadApi } from '../api'

interface ImagesUploadProps {
  /** 当前图片URL数组 */
  value?: string[]
  /** 值变化回调 */
  onChange?: (value: string[]) => void
  /** 最大数量，默认9；0 表示不限数量 */
  maxCount?: number
  /** 占位提示文字 */
  placeholder?: string
  /** 是否禁用 */
  disabled?: boolean
  /** 是否允许删除/替换已有图片（媒体删除权限） */
  canDelete?: boolean
  /** 自定义文件名（如产品编码），不含扩展名；也可传入函数动态生成 */
  customName?: string | ((file: File, index: number) => string)
}

const ImagesUpload: React.FC<ImagesUploadProps> = ({
  value = [],
  onChange,
  maxCount = 9,
  placeholder,
  disabled,
  canDelete = true,
  customName,
}) => {
  const inputRef = useRef<HTMLInputElement>(null)
  const activeIndexRef = useRef<number | null>(null)
  const [uploadingIndex, setUploadingIndex] = useState<number | null>(null)
  const [previewImages, setPreviewImages] = useState<string[]>(value || [])
  const [dragOver, setDragOver] = useState(false)

  useEffect(() => {
    const next = value || []
    // 内容一致时保持原引用，避免父组件每次渲染传入新数组导致无限更新
    setPreviewImages((prev) =>
      prev.length === next.length && prev.every((v, i) => v === next[i]) ? prev : next,
    )
  }, [value])

  // 统一的文件处理入口（点击选择与拖拽共用）
  const handleFiles = async (files: FileList | File[] | null | undefined) => {
    if (!files || files.length === 0) return

    const fileList = Array.from(files)
    let targetIndex = activeIndexRef.current ?? previewImages.length
    if (targetIndex < 0) targetIndex = 0
    if (targetIndex > previewImages.length) targetIndex = previewImages.length

    // 数量校验（maxCount<=0 表示不限数量）
    if (maxCount > 0 && targetIndex >= previewImages.length) {
      if (previewImages.length + fileList.length > maxCount) {
        message.warning(`最多上传 ${maxCount} 张图片`)
        activeIndexRef.current = null
        return
      }
    } else if (maxCount > 0 && fileList.length > maxCount) {
      message.warning(`最多上传 ${maxCount} 张图片`)
      activeIndexRef.current = null
      return
    }

    setUploadingIndex(targetIndex)
    const newImages = [...previewImages]
    let successCount = 0

    for (let i = 0; i < fileList.length; i++) {
      const file = fileList[i]
      if (!validateFile(file)) continue

      try {
        // 生成自定义文件名：函数形式直接调用（传入全局位置序号，含替换场景），字符串形式追加时间戳和序号避免覆盖
        let uploadCustomName: string | undefined
        if (typeof customName === 'function') {
          uploadCustomName = customName(file, targetIndex + i)
        } else if (customName) {
          uploadCustomName = `${customName}_${Date.now()}_${i}`
        }
        const res = await uploadApi.uploadImage(file, uploadCustomName)
        const payload = res?.data
        const url = payload?.data?.url || payload?.url

        if (url) {
          const idx = targetIndex + i
          if (idx >= 0 && idx < newImages.length) {
            newImages[idx] = url
          } else {
            newImages.push(url)
          }
          successCount++
          // 被替换的旧图不在此处删除: 保存成功后由后端对比差集清理
        } else {
          message.error(`第 ${i + 1} 张图片上传失败：未获取到图片地址，请重新上传`)
        }
      } catch (e: any) {
        const detail = e?.response?.data?.detail
        const reason =
          typeof detail === 'string' && detail
            ? detail
            : detail
              ? JSON.stringify(detail)
              : e?.message || '网络异常'
        message.error(`第 ${i + 1} 张图片上传失败：${reason}，请重新上传`)
      }
    }

    setPreviewImages(newImages)
    onChange?.(newImages)
    if (successCount > 0) {
      message.success(`成功上传 ${successCount} 张图片`)
    }
    if (successCount < fileList.length) {
      message.warning(`有 ${fileList.length - successCount} 张图片未上传成功，请重新上传`)
    }
    setUploadingIndex(null)
    activeIndexRef.current = null
  }

  const defaultMaxSize = 10 * 1024 * 1024
  const accept = '.jpg,.jpeg,.png,.gif,.webp,.bmp'
  const allowedExt = ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp']

  const validateFile = (file: File): boolean => {
    if (file.size > defaultMaxSize) {
      message.error(`图片「${file.name}」大小超过 10MB，请重新上传`)
      return false
    }
    const fileName = file.name.toLowerCase()
    const matched = allowedExt.some((ext) => fileName.endsWith(ext))
    if (!matched) {
      message.error(`图片「${file.name}」格式不支持（仅支持 ${allowedExt.join(', ')}），请重新上传`)
      return false
    }
    return true
  }

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    await handleFiles(e.target.files)
    e.target.value = ''
  }

  // 桌面拖拽上传
  const handleDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    if (disabled) return
    e.preventDefault()
    e.stopPropagation()
    setDragOver(false)
    const files = Array.from(e.dataTransfer.files || []).filter((f) => f.type.startsWith('image/'))
    if (files.length === 0) return
    await handleFiles(files)
  }

  // 剪贴板粘贴上传：支持直接粘贴截图/复制的图片文件，或粘贴图片 URL 文本
  const handlePaste = async (e: React.ClipboardEvent<HTMLDivElement>) => {
    if (disabled) return
    const dt = e.clipboardData
    if (!dt) return
    const files = Array.from(dt.files || []).filter((f) => f.type.startsWith('image/'))
    if (files.length > 0) {
      e.preventDefault()
      e.stopPropagation()
      await handleFiles(files)
      return
    }
    // 粘贴的是图片链接（纯文本或网页复制的 <img>）
    const text = dt.getData('text/plain') || dt.getData('text/html') || ''
    const m = text.match(/https?:\/\/[^\s"'<>]+\.(?:jpg|jpeg|png|gif|webp|bmp)/i)
    if (m) {
      e.preventDefault()
      e.stopPropagation()
      let targetIndex = activeIndexRef.current ?? previewImages.length
      if (targetIndex < 0) targetIndex = 0
      if (targetIndex > previewImages.length) targetIndex = previewImages.length
      if (maxCount > 0 && previewImages.length >= maxCount && targetIndex >= previewImages.length) {
        message.warning(`最多上传 ${maxCount} 张图片`)
        return
      }
      const newImages = [...previewImages]
      if (targetIndex < newImages.length) newImages[targetIndex] = m[0]
      else newImages.push(m[0])
      setPreviewImages(newImages)
      onChange?.(newImages)
      message.success('已添加粘贴的图片链接')
      activeIndexRef.current = null
    }
  }

  const handleRemove = (index: number) => {
    const newImages = previewImages.filter((_, i) => i !== index)
    setPreviewImages(newImages)
    onChange?.(newImages)
    // 不在此处删除 TOS 文件: 保存成功后由后端对比差集清理(避免未保存误删/共享误删)
  }

  const handleAdd = () => {
    if (maxCount > 0 && previewImages.length >= maxCount) {
      message.warning(`最多上传 ${maxCount} 张图片`)
      return
    }
    activeIndexRef.current = previewImages.length
    setUploadingIndex(previewImages.length)
    inputRef.current?.click()
  }

  const handleReplace = (index: number) => {
    if (disabled) return
    activeIndexRef.current = index
    setUploadingIndex(index)
    inputRef.current?.click()
  }

  return (
    <div
      tabIndex={0}
      onPaste={handlePaste}
      onDrop={handleDrop}
      onDragOver={(e) => {
        if (disabled) return
        e.preventDefault()
        e.stopPropagation()
        setDragOver(true)
      }}
      onDragLeave={(e) => {
        e.preventDefault()
        setDragOver(false)
      }}
      style={{
        border: dragOver ? '2px dashed #1677ff' : '2px dashed transparent',
        borderRadius: 8,
        padding: dragOver ? 10 : 12,
        background: dragOver ? '#f0f7ff' : undefined,
        transition: 'all 0.2s',
        outline: 'none',
      }}
    >
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}>
        {previewImages.map((url, index) => (
          <div
            key={`${url}-${index}`}
            style={{
              position: 'relative',
              width: 100,
              height: 100,
              borderRadius: 4,
              border: '1px solid #f0f0f0',
              overflow: 'hidden',
            }}
          >
            <Image
              src={url}
              width={100}
              height={100}
              style={{ objectFit: 'cover' }}
              placeholder={
                <div
                  style={{
                    width: 100,
                    height: 100,
                    background: '#f0f0f0',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                  }}
                >
                  <LoadingOutlined />
                </div>
              }
            />
            {!disabled && canDelete && (
              <>
                <Button
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  onClick={() => handleRemove(index)}
                  style={{ position: 'absolute', top: -8, right: -8, borderRadius: '50%' }}
                />
                <div
                  onClick={() => handleReplace(index)}
                  style={{
                    position: 'absolute',
                    bottom: 0,
                    left: 0,
                    right: 0,
                    height: 24,
                    background: 'rgba(0,0,0,0.5)',
                    color: '#fff',
                    fontSize: 12,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    cursor: 'pointer',
                  }}
                >
                  {uploadingIndex === index ? <LoadingOutlined /> : '替换'}
                </div>
              </>
            )}
          </div>
        ))}
        {(maxCount <= 0 || previewImages.length < maxCount) && !disabled && (
          <div
            onClick={handleAdd}
            style={{
              width: 100,
              height: 100,
              borderRadius: 4,
              border: '1px dashed #d9d9d9',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              cursor: 'pointer',
              color: '#999',
            }}
          >
            {uploadingIndex === previewImages.length ? <LoadingOutlined /> : <PlusOutlined />}
            <div style={{ fontSize: 12, marginTop: 4 }}>
              {placeholder || '上传图片'}
            </div>
            <div style={{ fontSize: 11 }}>
              {maxCount > 0 ? `${previewImages.length}/${maxCount}` : `已上传 ${previewImages.length} 张`}
            </div>
          </div>
        )}
      </div>
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        multiple
        style={{ display: 'none' }}
        onChange={(e) => handleFileChange(e)}
      />
    </div>
  )
}

export default ImagesUpload
