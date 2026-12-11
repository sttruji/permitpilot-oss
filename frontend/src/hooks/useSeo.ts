import { useEffect } from 'react'

type SeoProps = {
  title: string
  description: string
  canonical?: string
  ogImage?: string
  ogType?: 'website' | 'article'
  article?: {
    publishedTime?: string
    modifiedTime?: string
    author?: string
    section?: string
    tags?: string[]
  }
  jsonLd?: Record<string, unknown> | Record<string, unknown>[]
}

const SITE = 'https://permitpilot.example'
const DEFAULT_OG_IMAGE = `${SITE}/og-default.png`

function setMeta(selector: string, attrName: 'name' | 'property', attrValue: string, content: string) {
  let el = document.head.querySelector<HTMLMetaElement>(selector)
  if (!el) {
    el = document.createElement('meta')
    el.setAttribute(attrName, attrValue)
    document.head.appendChild(el)
  }
  el.setAttribute('content', content)
}

function setLink(rel: string, href: string) {
  let el = document.head.querySelector<HTMLLinkElement>(`link[rel="${rel}"]`)
  if (!el) {
    el = document.createElement('link')
    el.setAttribute('rel', rel)
    document.head.appendChild(el)
  }
  el.setAttribute('href', href)
}

export function useSeo({
  title,
  description,
  canonical,
  ogImage = DEFAULT_OG_IMAGE,
  ogType = 'website',
  article,
  jsonLd,
}: SeoProps) {
  useEffect(() => {
    const fullTitle = title.includes('PermitPilot') ? title : `${title} | PermitPilot`
    document.title = fullTitle

    setMeta('meta[name="description"]', 'name', 'description', description)
    setMeta('meta[property="og:title"]', 'property', 'og:title', fullTitle)
    setMeta('meta[property="og:description"]', 'property', 'og:description', description)
    setMeta('meta[property="og:type"]', 'property', 'og:type', ogType)
    setMeta('meta[property="og:image"]', 'property', 'og:image', ogImage)
    setMeta('meta[name="twitter:title"]', 'name', 'twitter:title', fullTitle)
    setMeta('meta[name="twitter:description"]', 'name', 'twitter:description', description)
    setMeta('meta[name="twitter:image"]', 'name', 'twitter:image', ogImage)

    const canonicalUrl = canonical ? (canonical.startsWith('http') ? canonical : `${SITE}${canonical}`) : `${SITE}${window.location.pathname}`
    setLink('canonical', canonicalUrl)
    setMeta('meta[property="og:url"]', 'property', 'og:url', canonicalUrl)

    if (article) {
      if (article.publishedTime) setMeta('meta[property="article:published_time"]', 'property', 'article:published_time', article.publishedTime)
      if (article.modifiedTime) setMeta('meta[property="article:modified_time"]', 'property', 'article:modified_time', article.modifiedTime)
      if (article.author) setMeta('meta[property="article:author"]', 'property', 'article:author', article.author)
      if (article.section) setMeta('meta[property="article:section"]', 'property', 'article:section', article.section)
    }

    let scriptEl = document.head.querySelector<HTMLScriptElement>('script[data-seo-jsonld="true"]')
    if (jsonLd) {
      if (!scriptEl) {
        scriptEl = document.createElement('script')
        scriptEl.type = 'application/ld+json'
        scriptEl.setAttribute('data-seo-jsonld', 'true')
        document.head.appendChild(scriptEl)
      }
      scriptEl.textContent = JSON.stringify(jsonLd)
    } else if (scriptEl) {
      scriptEl.remove()
    }
  }, [title, description, canonical, ogImage, ogType, article, jsonLd])
}

export const ORG_JSONLD = {
  '@context': 'https://schema.org',
  '@type': 'Organization',
  name: 'PermitPilot',
  url: SITE,
  logo: `${SITE}/favicon.svg`,
  description:
    'AI-powered pre-submission review for San José, CA, Austin, TX, and New York City residential permit packets.',
  areaServed: [
    { '@type': 'City', name: 'San José, California' },
    { '@type': 'City', name: 'Austin, Texas' },
    { '@type': 'City', name: 'New York, New York' },
  ],
  sameAs: [],
}

export function articleJsonLd(opts: {
  headline: string
  description: string
  slug: string
  datePublished: string
  dateModified?: string
}) {
  return {
    '@context': 'https://schema.org',
    '@type': 'Article',
    headline: opts.headline,
    description: opts.description,
    image: `${SITE}/og-default.png`,
    datePublished: opts.datePublished,
    dateModified: opts.dateModified ?? opts.datePublished,
    author: { '@type': 'Organization', name: 'PermitPilot' },
    publisher: ORG_JSONLD,
    mainEntityOfPage: {
      '@type': 'WebPage',
      '@id': `${SITE}/guides/${opts.slug}`,
    },
  }
}

export function faqJsonLd(qa: Array<{ q: string; a: string }>) {
  return {
    '@context': 'https://schema.org',
    '@type': 'FAQPage',
    mainEntity: qa.map((item) => ({
      '@type': 'Question',
      name: item.q,
      acceptedAnswer: { '@type': 'Answer', text: item.a },
    })),
  }
}
