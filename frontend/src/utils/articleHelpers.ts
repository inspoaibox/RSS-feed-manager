import type { Article, TranslationStatus } from '@/types'

export const formatDateForInput = (date: Date): string => {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

export const getStartOfDay = (dateStr: string): string => {
  return new Date(dateStr + 'T00:00:00').toISOString()
}

export const getEndOfDay = (dateStr: string): string => {
  return new Date(dateStr + 'T23:59:59').toISOString()
}

export const getToday = () => formatDateForInput(new Date())

export const getYesterday = () => {
  const yesterday = new Date()
  yesterday.setDate(yesterday.getDate() - 1)
  return formatDateForInput(yesterday)
}

export const stripHtml = (html: string | null | undefined): string => {
  if (!html) return ''
  const doc = new DOMParser().parseFromString(html, 'text/html')
  return doc.body.textContent || ''
}

export const parseTranslation = (translation: string | null | undefined): { title: string; content: string } => {
  if (!translation) return { title: '', content: '' }
  try {
    const data = JSON.parse(translation)
    return { title: data.title || '', content: data.content || '' }
  } catch {
    return { title: '', content: translation }
  }
}

export const getDisplayTitle = (article: Article): string => {
  const translatedData = parseTranslation(article.translation)
  return translatedData.title || article.title
}

export const getTranslationStatus = (article: Article): TranslationStatus => {
  return article.translation_status || (article.translation ? 'completed' : 'none')
}

export const isTranslationActive = (status: TranslationStatus): boolean => {
  return status === 'queued' || status === 'translating'
}

export const getTranslationStatusText = (status: TranslationStatus): string => {
  switch (status) {
    case 'queued': return '待翻译'
    case 'translating': return '翻译中'
    case 'completed': return '已翻译'
    case 'failed': return '翻译失败'
    default: return ''
  }
}

export const getTranslationStatusClass = (status: TranslationStatus): string => {
  switch (status) {
    case 'queued':
      return 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-900/30 dark:text-amber-200 dark:border-amber-700'
    case 'translating':
      return 'bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-900/30 dark:text-blue-200 dark:border-blue-700'
    case 'completed':
      return 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-900/30 dark:text-emerald-200 dark:border-emerald-700'
    case 'failed':
      return 'bg-red-50 text-red-700 border-red-200 dark:bg-red-900/30 dark:text-red-200 dark:border-red-700'
    default:
      return ''
  }
}
