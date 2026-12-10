export type AmazonMarketplaceId =
  | 'us'
  | 'ca'
  | 'mx'
  | 'br'
  | 'uk'
  | 'de'
  | 'fr'
  | 'it'
  | 'es'
  | 'nl'
  | 'be'
  | 'se'
  | 'pl'
  | 'ie'
  | 'tr'
  | 'ae'
  | 'jp'
  | 'sg'
  | 'au'

export interface AmazonMarketplaceConfig {
  id: AmazonMarketplaceId
  label: string
  shortLabel: string
  domain: string
  locale: string
  copyLanguage: string
  onImageCopyLanguage: string
  localGuidance: string[]
  allowsCjkVisibleCopy: boolean
  /** ERP 里 stores.site / 店铺编码的写法，用于「选了店铺就同步目标站点」 */
  siteAliases: string[]
}

export const DEFAULT_AMAZON_MARKETPLACE_ID: AmazonMarketplaceId = 'us'

export const AMAZON_MARKETPLACES: AmazonMarketplaceConfig[] = [
  {
    id: 'us',
    label: '美国站',
    shortLabel: 'US',
    domain: 'Amazon.com',
    locale: 'en-US',
    copyLanguage: 'US English',
    onImageCopyLanguage: 'US-English',
    siteAliases: ['美国', 'US', 'USA', 'COM'],
    localGuidance: [
      'Use concise US-English customer-facing copy with natural American spelling, phrasing, and units.',
      'Avoid machine-translated phrasing, Chinese copy, and non-US marketplace wording in visible text.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'ca',
    label: '加拿大站',
    shortLabel: 'CA',
    domain: 'Amazon.ca',
    locale: 'en-CA',
    copyLanguage: 'Canadian English',
    onImageCopyLanguage: 'Canadian English',
    siteAliases: ['加拿大', 'CA', 'CAN'],
    localGuidance: [
      'Use concise Canadian English customer-facing copy with Canadian spelling and metric units where relevant.',
      'Avoid Chinese copy and US-only wording such as imperial units when the listing is metric-first.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'mx',
    label: '墨西哥站',
    shortLabel: 'MX',
    domain: 'Amazon.com.mx',
    locale: 'es-MX',
    copyLanguage: 'Mexican Spanish',
    onImageCopyLanguage: 'Mexican Spanish',
    siteAliases: ['墨西哥', 'MX', 'MEX'],
    localGuidance: [
      'Use concise Mexican Spanish customer-facing copy with local vocabulary and metric units.',
      'Avoid Spain-Spanish expressions, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'br',
    label: '巴西站',
    shortLabel: 'BR',
    domain: 'Amazon.com.br',
    locale: 'pt-BR',
    copyLanguage: 'Brazilian Portuguese',
    onImageCopyLanguage: 'Brazilian Portuguese',
    siteAliases: ['巴西', 'BR', 'BRA'],
    localGuidance: [
      'Use concise Brazilian Portuguese customer-facing copy with local spelling and metric units.',
      'Avoid European Portuguese wording, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'uk',
    label: '英国站',
    shortLabel: 'UK',
    domain: 'Amazon.co.uk',
    locale: 'en-GB',
    copyLanguage: 'British English',
    onImageCopyLanguage: 'British English',
    siteAliases: ['英国', 'UK', 'GB', 'GBR'],
    localGuidance: [
      'Use concise British English customer-facing copy with British spelling (colour, personalised) and metric units.',
      'Avoid American spelling, Chinese copy, and US-only wording.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'de',
    label: '德国站',
    shortLabel: 'DE',
    domain: 'Amazon.de',
    locale: 'de-DE',
    copyLanguage: 'German',
    onImageCopyLanguage: 'German',
    siteAliases: ['德国', 'DE', 'DEU'],
    localGuidance: [
      'Use concise natural German customer-facing copy suitable for Amazon.de shoppers.',
      'Use German spelling and units where relevant; avoid English, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'fr',
    label: '法国站',
    shortLabel: 'FR',
    domain: 'Amazon.fr',
    locale: 'fr-FR',
    copyLanguage: 'French',
    onImageCopyLanguage: 'French',
    siteAliases: ['法国', 'FR', 'FRA'],
    localGuidance: [
      'Use concise natural French customer-facing copy suitable for Amazon.fr shoppers.',
      'Use French accents, phrasing, and units where relevant; avoid English, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'it',
    label: '意大利站',
    shortLabel: 'IT',
    domain: 'Amazon.it',
    locale: 'it-IT',
    copyLanguage: 'Italian',
    onImageCopyLanguage: 'Italian',
    siteAliases: ['意大利', 'IT', 'ITA'],
    localGuidance: [
      'Use concise natural Italian customer-facing copy suitable for Amazon.it shoppers.',
      'Use Italian phrasing and units where relevant; avoid English, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'es',
    label: '西班牙站',
    shortLabel: 'ES',
    domain: 'Amazon.es',
    locale: 'es-ES',
    copyLanguage: 'Spanish',
    onImageCopyLanguage: 'Spanish',
    siteAliases: ['西班牙', 'ES', 'ESP'],
    localGuidance: [
      'Use concise natural Spanish customer-facing copy suitable for Amazon.es shoppers.',
      'Use Spanish phrasing and units where relevant; avoid English, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'nl',
    label: '荷兰站',
    shortLabel: 'NL',
    domain: 'Amazon.nl',
    locale: 'nl-NL',
    copyLanguage: 'Dutch',
    onImageCopyLanguage: 'Dutch',
    siteAliases: ['荷兰', 'NL', 'NLD'],
    localGuidance: [
      'Use concise natural Dutch customer-facing copy suitable for Amazon.nl shoppers.',
      'Use Dutch spelling and metric units; avoid English, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'be',
    label: '比利时站',
    shortLabel: 'BE',
    domain: 'Amazon.com.be',
    locale: 'fr-BE',
    copyLanguage: 'French',
    onImageCopyLanguage: 'French',
    siteAliases: ['比利时', 'BE', 'BEL'],
    localGuidance: [
      'Use concise natural French customer-facing copy suitable for Amazon.com.be shoppers; Dutch is acceptable only when the listing itself is Dutch.',
      'Use French accents and metric units; avoid English, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'se',
    label: '瑞典站',
    shortLabel: 'SE',
    domain: 'Amazon.se',
    locale: 'sv-SE',
    copyLanguage: 'Swedish',
    onImageCopyLanguage: 'Swedish',
    siteAliases: ['瑞典', 'SE', 'SWE'],
    localGuidance: [
      'Use concise natural Swedish customer-facing copy suitable for Amazon.se shoppers.',
      'Use Swedish spelling and metric units; avoid English, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'pl',
    label: '波兰站',
    shortLabel: 'PL',
    domain: 'Amazon.pl',
    locale: 'pl-PL',
    copyLanguage: 'Polish',
    onImageCopyLanguage: 'Polish',
    siteAliases: ['波兰', 'PL', 'POL'],
    localGuidance: [
      'Use concise natural Polish customer-facing copy suitable for Amazon.pl shoppers, with correct diacritics.',
      'Use metric units; avoid English, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'ie',
    label: '爱尔兰站',
    shortLabel: 'IE',
    domain: 'Amazon.ie',
    locale: 'en-IE',
    copyLanguage: 'English',
    onImageCopyLanguage: 'English',
    siteAliases: ['爱尔兰', 'IE', 'IRL'],
    localGuidance: [
      'Use concise natural English customer-facing copy suitable for Amazon.ie shoppers, with metric units.',
      'Avoid Chinese copy and US-only wording such as imperial units.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'tr',
    label: '土耳其站',
    shortLabel: 'TR',
    domain: 'Amazon.com.tr',
    locale: 'tr-TR',
    copyLanguage: 'Turkish',
    onImageCopyLanguage: 'Turkish',
    siteAliases: ['土耳其', 'TR', 'TUR'],
    localGuidance: [
      'Use concise natural Turkish customer-facing copy suitable for Amazon.com.tr shoppers, with correct Turkish characters.',
      'Use metric units; avoid English, Chinese copy, and literal machine translation.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'ae',
    label: '阿联酋站',
    shortLabel: 'AE',
    domain: 'Amazon.ae',
    locale: 'en-AE',
    copyLanguage: 'English',
    onImageCopyLanguage: 'English',
    siteAliases: ['阿联酋', 'AE', 'ARE', 'UAE'],
    localGuidance: [
      'Use concise natural English customer-facing copy suitable for Amazon.ae shoppers; metric units only.',
      'Do not add Arabic text unless the listing already uses it; avoid Chinese copy and any religious or cultural claims.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'jp',
    label: '日本站',
    shortLabel: 'JP',
    domain: 'Amazon.co.jp',
    locale: 'ja-JP',
    copyLanguage: 'Japanese',
    onImageCopyLanguage: 'Japanese',
    siteAliases: ['日本', 'JP', 'JPN'],
    localGuidance: [
      'Use concise natural Japanese customer-facing copy suitable for Amazon.co.jp shoppers.',
      'Japanese visible text may use Japanese characters; avoid Simplified Chinese UI wording and awkward direct translation.',
    ],
    allowsCjkVisibleCopy: true,
  },
  {
    id: 'sg',
    label: '新加坡站',
    shortLabel: 'SG',
    domain: 'Amazon.sg',
    locale: 'en-SG',
    copyLanguage: 'English',
    onImageCopyLanguage: 'English',
    siteAliases: ['新加坡', 'SG', 'SGP'],
    localGuidance: [
      'Use concise natural English customer-facing copy suitable for Amazon.sg shoppers, with metric units.',
      'Avoid Chinese copy and US-only wording such as imperial units.',
    ],
    allowsCjkVisibleCopy: false,
  },
  {
    id: 'au',
    label: '澳大利亚站',
    shortLabel: 'AU',
    domain: 'Amazon.com.au',
    locale: 'en-AU',
    copyLanguage: 'Australian English',
    onImageCopyLanguage: 'Australian English',
    siteAliases: ['澳大利亚', '澳洲', 'AU', 'AUS'],
    localGuidance: [
      'Use concise Australian English customer-facing copy with Australian spelling and metric units.',
      'Avoid American spelling, Chinese copy, and US-only wording.',
    ],
    allowsCjkVisibleCopy: false,
  },
]

const MARKETPLACE_BY_ID = new Map(AMAZON_MARKETPLACES.map((marketplace) => [marketplace.id, marketplace]))

const MARKETPLACE_BY_ALIAS = new Map<string, AmazonMarketplaceConfig>()
for (const marketplace of AMAZON_MARKETPLACES) {
  for (const alias of marketplace.siteAliases) {
    MARKETPLACE_BY_ALIAS.set(alias.toUpperCase(), marketplace)
  }
}

export function isAmazonMarketplaceId(value: unknown): value is AmazonMarketplaceId {
  return typeof value === 'string' && MARKETPLACE_BY_ID.has(value as AmazonMarketplaceId)
}

export function normalizeAmazonMarketplaceId(value: unknown): AmazonMarketplaceId {
  return isAmazonMarketplaceId(value) ? value : DEFAULT_AMAZON_MARKETPLACE_ID
}

export function getAmazonMarketplace(value: unknown): AmazonMarketplaceConfig {
  return MARKETPLACE_BY_ID.get(normalizeAmazonMarketplaceId(value)) ?? AMAZON_MARKETPLACES[0]
}

export function getAmazonMarketplaceLabel(value: unknown): string {
  return getAmazonMarketplace(value).label
}

export function getAmazonMarketplaceShortLabel(value: unknown): string {
  return getAmazonMarketplace(value).shortLabel
}

/**
 * 从 ERP 店铺信息推断目标站点。
 *
 * 两个来源：`stores.site`（中文站名，或 US/CA/AU/UK 这类简写）与店铺编码（G-BE / G-SE …）。
 * 识别不出返回 null —— 调用方应保持用户当前选择，不要擅自改成默认的「美国站」。
 */
export function resolveMarketplaceIdFromStore(
  site?: string | null,
  storeName?: string | null,
): AmazonMarketplaceId | null {
  const siteKey = (site || '').trim().toUpperCase()
  if (siteKey) {
    const hit = MARKETPLACE_BY_ALIAS.get(siteKey)
    if (hit) return hit.id
  }

  const nameKey = (storeName || '').trim().toUpperCase()
  if (nameKey) {
    const direct = MARKETPLACE_BY_ALIAS.get(nameKey)
    if (direct) return direct.id
    // G-BE / EU-G-023 这类编码：取末尾两位国家码
    const tail = nameKey.match(/(?:^|[-_])([A-Z]{2})$/)
    if (tail) {
      const byTail = MARKETPLACE_BY_ALIAS.get(tail[1])
      if (byTail) return byTail.id
    }
  }

  return null
}
