import { getActiveApiProfile, getCustomProviderDefinition, isAliyunQwenImageProfile } from './apiProfiles'
import { applyServerProfile } from './serverConfig'
import { callFalAiImageApi } from './falAiImageApi'
import { callOpenAICompatibleImageApi } from './openaiCompatibleImageApi'
import { callVolcengineImageApi } from './volcengineImageApi'
import { callAliyunQwenImageApi } from './aliyunQwenImageApi'
import { appendOutputResolutionToPrompt, type CallApiOptions, type CallApiResult } from './imageApiShared'

export type { CallApiOptions, CallApiResult } from './imageApiShared'
export { normalizeBaseUrl } from './devProxy'

export async function callImageApi(opts: CallApiOptions): Promise<CallApiResult> {
  // 最后一层兜底：本地没填 Key 且管理员托管了通道时，这里改走服务端代理。
  // （上层 settings/画像的组装路径很多，容易在某一层丢掉覆盖，所以出口再判一次）
  const profile = applyServerProfile(getActiveApiProfile(opts.settings), 'image')
  const prompt = appendOutputResolutionToPrompt(opts.prompt, opts.params.size)
  const requestOpts = prompt === opts.prompt ? opts : { ...opts, prompt }
  if (profile.provider === 'fal') return callFalAiImageApi(requestOpts, profile)
  if (profile.provider === 'volcengine') return callVolcengineImageApi(requestOpts, profile)
  if (isAliyunQwenImageProfile(profile)) return callAliyunQwenImageApi(requestOpts, profile)

  return callOpenAICompatibleImageApi(requestOpts, profile, getCustomProviderDefinition(opts.settings, profile.provider))
}
