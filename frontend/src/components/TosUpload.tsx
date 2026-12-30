import React, { useRef, useState } from 'react'
import { Button, Image, message } from 'antd'
import { UploadOutlined, DeleteOutlined, LoadingOutlined, VideoCameraOutlined } from '@ant-design/icons'
import { uploadApi } from '../api'

interface TosUploadProps {
  /** 当前URL值 */
  value?: string
  /** 值变化回调 */
  onChange?: (value: string | undefined) => void
  /** 上传类型：image / video */
  type: 'image' | 'video'
  /** 已上传文件大小限制（字节），默认图片 10MB / 视频 200MB */
  maxSize?: number
  /** 占位提示文字 */
  placeholder?: string
  /** 是否禁用 */
  disabled?: boolean
  /** 自定义文件名（如产品编码），不含扩展名 */
  customName?: string
}

/**
 * 火山引擎 TOS 文件上传组件
 *
 * - type="image"：图片上传，显示缩略图预览
 * - type="video"：视频上传，显示视频预览
 *
 * 上传成功后将返回的URL写入父表单（受控组件，配合 Form.Item 使用）。
 */
const TosUpload: React.FC<TosUploadProps> = ({
  value,
  onChange,
  type,
  maxSize,
  placeholder,
  disabled,
  customName,
}) => {
  const inputRef = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  // 第一跳（浏览器→后端）进度；到 100% 后是后端转存 TOS 阶段（视频分片并发上传）
  const [progress, setProgress] = useState(0)

  // 默认大小限制
  const defaultMaxSize = type === 'image' ? 10 * 1024 * 1024 : 200 * 1024 * 1024
  const maxBytes = maxSize ?? defaultMaxSize

  // 允许的扩展名
  const accept =
    type === 'image'
      ? '.jpg,.jpeg,.png,.gif,.webp,.bmp'
      : '.mp4,.mov,.avi,.wmv,.flv,.mkv,.webm'

  const allowedExt =
    type === 'image'
      ? ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp']
      : ['.mp4', '.mov', '.avi', '.wmv', '.flv', '.mkv', '.webm']

  const handleClick = () => {
    if (disabled || uploading) return
    inputRef.current?.click()
  }

  const validateFile = (file: File): boolean => {
    if (file.size > maxBytes) {
      const mb = Math.floor(maxBytes / 1024 / 1024)
      message.error(`文件大小不能超过 ${mb}MB`)
      return false
    }
    const fileName = file.name.toLowerCase()
    const matched = allowedExt.some((ext) => fileName.endsWith(ext))
    if (!matched) {
      message.error(`不支持的文件格式，允许：${allowedExt.join(', ')}`)
      return false
    }
    return true
  }

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return

    // 重置 input，允许重复选择同一文件
    e.target.value = ''

    if (!validateFile(file)) return

    setUploading(true)
    setProgress(0)
    try {
      const res =
        type === 'image'
          ? await uploadApi.uploadImage(file, customName, undefined, setProgress)
          : await uploadApi.uploadVideo(file, customName, setProgress)

      // 兼容两种后端返回格式：{ data: { url } } 或 { url }
      const payload = res?.data
      const url = payload?.data?.url || payload?.url

      if (url) {
        onChange?.(url)
        message.success(`${type === 'image' ? '图片' : '视频'}上传成功`)
      } else {
        console.error('上传响应异常：', payload)
        message.error('上传失败：未获取到URL')
      }
    } catch (e: any) {
      const errMsg = e?.response?.data?.detail || e?.message || '上传失败'
      message.error(errMsg)
    } finally {
      setUploading(false)
    }
  }

  const handleRemove = () => {
    // 传空串而非 undefined: undefined 会被 JSON 序列化丢弃, 导致后端跳过更新而删不掉
    onChange?.("")
  }

  // 渲染已上传内容预览
  const renderPreview = () => {
    if (!value) return null
    if (type === 'image') {
      return (
        <div style={{ marginTop: 8, position: 'relative', display: 'inline-block' }}>
          <Image
            src={value}
            width={100}
            height={100}
            style={{ objectFit: 'cover', borderRadius: 4, border: '1px solid #f0f0f0' }}
            placeholder={
              <div
                style={{
                  width: 100,
                  height: 100,
                  background: '#f0f0f0',
                  borderRadius: 4,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <LoadingOutlined />
              </div>
            }
          />
          {!disabled && (
            <Button
              size="small"
              danger
              icon={<DeleteOutlined />}
              onClick={handleRemove}
              style={{ position: 'absolute', top: -8, right: -8, borderRadius: '50%' }}
            />
          )}
        </div>
      )
    }
    // 视频预览
    return (
      <div style={{ marginTop: 8, position: 'relative', display: 'inline-block' }}>
        <video
          key={value}
          src={value}
          controls
          preload="metadata"
          style={{ width: 200, maxHeight: 150, borderRadius: 4, background: '#000' }}
        />
        {!disabled && (
          <Button
            size="small"
            danger
            icon={<DeleteOutlined />}
            onClick={handleRemove}
            style={{ position: 'absolute', top: -8, right: -8, borderRadius: '50%' }}
          />
        )}
      </div>
    )
  }

  return (
    <div>
      {!value && (
        <Button
          icon={uploading ? <LoadingOutlined /> : type === 'image' ? <UploadOutlined /> : <VideoCameraOutlined />}
          loading={uploading}
          disabled={disabled || uploading}
          onClick={handleClick}
        >
      {uploading
        ? progress >= 100
          ? '转存中...'
          : `上传中 ${progress}%`
        : placeholder || (type === 'image' ? '上传图片' : '上传视频')}
        </Button>
      )}
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        style={{ display: 'none' }}
        onChange={handleFileChange}
      />
      {renderPreview()}
    </div>
  )
}

export default TosUpload

const MAX_IMAGES = 30

/** 多图上传（可多选本地图片）：值为 URL 数组，缩略图预览 + 删除，单张失败不影响其余 */
export const ImagesUpload: React.FC<{
  value?: string[]
  onChange?: (value: string[]) => void
  disabled?: boolean
  placeholder?: string
}> = ({ value, onChange, disabled, placeholder }) => {
  const inputRef = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  const [progress, setProgress] = useState({ done: 0, total: 0, percent: 0 })
  const images = value || []
  const allowedExt = ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp']
  const maxBytes = 10 * 1024 * 1024

  const handleClick = () => {
    if (disabled || uploading || images.length >= MAX_IMAGES) return
    inputRef.current?.click()
  }

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || [])
    e.target.value = ''
    if (!files.length) return
    const remaining = MAX_IMAGES - images.length
    if (remaining <= 0) {
      message.error(`最多上传 ${MAX_IMAGES} 张图片`)
      return
    }
    const valid: File[] = []
    for (const file of files) {
      if (file.size > maxBytes) {
        message.error(`${file.name} 超过 10MB`)
        continue
      }
      const lower = file.name.toLowerCase()
      if (!allowedExt.some((ext) => lower.endsWith(ext))) {
        message.error(`${file.name} 格式不支持，允许：${allowedExt.join(', ')}`)
        continue
      }
      valid.push(file)
    }
    if (!valid.length) return
    const toUpload = valid.slice(0, remaining)
    if (valid.length > remaining) {
      message.warning(`最多上传 ${MAX_IMAGES} 张图片，本次仅上传前 ${remaining} 张`)
    }

    setUploading(true)
    setProgress({ done: 0, total: toUpload.length, percent: 0 })
    const uploaded: string[] = []
    let lastErr = ''
    for (let i = 0; i < toUpload.length; i += 1) {
      setProgress({ done: i, total: toUpload.length, percent: 0 })
      try {
        const res = await uploadApi.uploadImage(toUpload[i], undefined, undefined, (p) => {
          setProgress({ done: i, total: toUpload.length, percent: p })
        })
        const payload = res?.data
        const url = payload?.data?.url || payload?.url
        if (url) uploaded.push(url)
        else lastErr = '上传失败：未获取到URL'
      } catch (err: any) {
        lastErr = err?.response?.data?.detail || err?.message || '上传失败'
      }
    }
    setUploading(false)
    if (uploaded.length) {
      onChange?.([...images, ...uploaded])
      if (lastErr) message.warning(`已上传 ${uploaded.length} 张，部分失败：${lastErr}`)
      else message.success(`已上传 ${uploaded.length} 张图片`)
    } else if (lastErr) {
      message.error(lastErr)
    }
  }

  const handleRemove = (index: number) => {
    onChange?.(images.filter((_, i) => i !== index))
  }

  return (
    <div>
      {images.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}>
          {images.map((url, index) => (
            <div key={`${url}-${index}`} style={{ position: 'relative', display: 'inline-block' }}>
              <Image
                src={url}
                width={100}
                height={100}
                style={{ objectFit: 'cover', borderRadius: 4, border: '1px solid #f0f0f0' }}
              />
              {!disabled && (
                <Button
                  size="small"
                  danger
                  disabled={uploading}
                  icon={<DeleteOutlined />}
                  onClick={() => handleRemove(index)}
                  style={{ position: 'absolute', top: -8, right: -8, borderRadius: '50%' }}
                />
              )}
            </div>
          ))}
        </div>
      )}
      <div style={{ marginTop: images.length ? 8 : 0 }}>
        <Button
          icon={uploading ? <LoadingOutlined /> : <UploadOutlined />}
          loading={uploading}
          disabled={disabled || uploading || images.length >= MAX_IMAGES}
          onClick={handleClick}
        >
          {uploading
            ? progress.percent >= 100
              ? `转存中 ${progress.done + 1}/${progress.total}...`
              : `上传中 ${progress.done + 1}/${progress.total}（${progress.percent}%）`
            : placeholder || (images.length ? '继续添加图片' : '上传图片（可多选）')}
        </Button>
        {images.length > 0 && (
          <span style={{ marginLeft: 8, fontSize: 12, color: '#8c8c8c' }}>已选 {images.length} 张</span>
        )}
      </div>
      <input
        ref={inputRef}
        type="file"
        accept=".jpg,.jpeg,.png,.gif,.webp,.bmp"
        multiple
        style={{ display: 'none' }}
        onChange={handleFileChange}
      />
    </div>
  )
}

const MAX_VIDEOS = 6

/** 多视频上传（最多 6 个）：值为 URL 数组，预览样式与 TosUpload 视频一致 */
export const VideosUpload: React.FC<{
  value?: string[]
  onChange?: (value: string[] | undefined) => void
  disabled?: boolean
  /** 是否允许删除已有视频（媒体删除权限） */
  canDelete?: boolean
  placeholder?: string
}> = ({ value, onChange, disabled, canDelete = true, placeholder }) => {
  const inputRef = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  const [progress, setProgress] = useState(0)
  const videos = value || []

  const handleClick = () => {
    if (disabled || uploading || videos.length >= MAX_VIDEOS) return
    inputRef.current?.click()
  }

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    e.target.value = ''

    if (file.size > 200 * 1024 * 1024) {
      message.error('文件大小不能超过 200MB')
      return
    }
    const fileName = file.name.toLowerCase()
    const allowed = ['.mp4', '.mov', '.avi', '.wmv', '.flv', '.mkv', '.webm']
    if (!allowed.some((ext) => fileName.endsWith(ext))) {
      message.error(`不支持的文件格式，允许：${allowed.join(', ')}`)
      return
    }
    if (videos.length >= MAX_VIDEOS) {
      message.error(`产品视频最多 ${MAX_VIDEOS} 个`)
      return
    }

    setUploading(true)
    setProgress(0)
    try {
      const res = await uploadApi.uploadVideo(file, undefined, setProgress)
      const payload = res?.data
      const url = payload?.data?.url || payload?.url
      if (url) {
        onChange?.([...videos, url])
        message.success('视频上传成功')
      } else {
        console.error('上传响应异常：', payload)
        message.error('上传失败：未获取到URL')
      }
    } catch (err: any) {
      const errMsg = err?.response?.data?.detail || err?.message || '上传失败'
      message.error(errMsg)
    } finally {
      setUploading(false)
    }
  }

  const handleRemove = (index: number) => {
    const next = videos.filter((_, i) => i !== index)
    // 必须始终传数组(含空数组): 传 undefined 会被 JSON 序列化丢弃, 导致后端跳过更新
    onChange?.(next)
  }

  return (
    <div>
      {videos.map((v, i) => (
        <div key={`${v}-${i}`} style={{ marginTop: 8, position: 'relative', display: 'inline-block', marginRight: 8 }}>
          <video
            src={v}
            controls
            preload="metadata"
            style={{ width: 200, maxHeight: 150, borderRadius: 4, background: '#000' }}
          />
          {!disabled && canDelete && (
            <Button
              size="small"
              danger
              icon={<DeleteOutlined />}
              onClick={() => handleRemove(i)}
              style={{ position: 'absolute', top: -8, right: -8, borderRadius: '50%' }}
            />
          )}
        </div>
      ))}
      {videos.length < MAX_VIDEOS && (
        <div style={{ marginTop: 8 }}>
          <Button
            icon={uploading ? <LoadingOutlined /> : <VideoCameraOutlined />}
            loading={uploading}
            disabled={disabled || uploading}
            onClick={handleClick}
          >
            {uploading
              ? progress >= 100
                ? '转存中...'
                : `上传中 ${progress}%`
              : placeholder || (videos.length ? '继续添加视频' : '上传产品视频')}
          </Button>
          {videos.length > 0 && (
            <span style={{ marginLeft: 8, fontSize: 12, color: '#999' }}>{videos.length}/{MAX_VIDEOS}</span>
          )}
        </div>
      )}
      <input
        ref={inputRef}
        type="file"
        accept=".mp4,.mov,.avi,.wmv,.flv,.mkv,.webm"
        style={{ display: 'none' }}
        onChange={handleFileChange}
      />
    </div>
  )
}
