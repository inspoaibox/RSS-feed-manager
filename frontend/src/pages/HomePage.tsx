import { getApiErrorMessage } from '@/utils/apiError'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { RefreshCw, Check, Star, ExternalLink, Search, SortAsc, SortDesc, X, Languages, FileText, Loader2, ChevronLeft, ChevronRight, Calendar } from 'lucide-react'
import api from '@/services/api'
import { sanitizeHtml } from '@/utils/sanitizeHtml'
import { safeExternalUrl } from '@/utils/safeExternalUrl'
import type { Article, PaginatedResponse, TranslationStatus } from '@/types'
import clsx from 'clsx'

// Helper to get date string in YYYY-MM-DD format for date input
const formatDateForInput = (date: Date): string => {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

// Get start of day in local timezone as ISO string
const getStartOfDay = (dateStr: string): string => {
  const date = new Date(dateStr + 'T00:00:00')
  return date.toISOString()
}

// Get end of day in local timezone as ISO string  
const getEndOfDay = (dateStr: string): string => {
  const date = new Date(dateStr + 'T23:59:59')
  return date.toISOString()
}

// Get today's date string
const getToday = () => formatDateForInput(new Date())

// Get yesterday's date string
const getYesterday = () => {
  const yesterday = new Date()
  yesterday.setDate(yesterday.getDate() - 1)
  return formatDateForInput(yesterday)
}

// Helper function to strip HTML tags and get plain text
const stripHtml = (html: string | null | undefined): string => {
  if (!html) return ''
  const doc = new DOMParser().parseFromString(html, 'text/html')
  return doc.body.textContent || ''
}

// Helper function to parse translation JSON (title and content)
const parseTranslation = (translation: string | null | undefined): { title: string; content: string } => {
  if (!translation) return { title: '', content: '' }
  
  try {
    const data = JSON.parse(translation)
    return {
      title: data.title || '',
      content: data.content || ''
    }
  } catch {
    // Fallback for old format (plain text)
    return { title: '', content: translation }
  }
}

const getDisplayTitle = (article: Article): string => {
  const translatedData = parseTranslation(article.translation)
  return translatedData.title || article.title
}

const getTranslationStatus = (article: Article): TranslationStatus => {
  return article.translation_status || (article.translation ? 'completed' : 'none')
}

const isTranslationActive = (status: TranslationStatus): boolean => {
  return status === 'queued' || status === 'translating'
}

const getTranslationStatusText = (status: TranslationStatus): string => {
  switch (status) {
    case 'queued':
      return '待翻译'
    case 'translating':
      return '翻译中'
    case 'completed':
      return '已翻译'
    case 'failed':
      return '翻译失败'
    default:
      return ''
  }
}

const getTranslationStatusClass = (status: TranslationStatus): string => {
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

const PAGE_SIZE = 30

export default function HomePage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const queryClient = useQueryClient()
  const articleListRef = useRef<HTMLDivElement | null>(null)
  const [selectedArticle, setSelectedArticle] = useState<Article | null>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const [isSearching, setIsSearching] = useState(false)
  const [sortBy, setSortBy] = useState<'published_at' | 'created_at' | 'title'>('published_at')
  const [sortOrder, setSortOrder] = useState<'desc' | 'asc'>('desc')
  const [showTranslation, setShowTranslation] = useState(true)
  const [currentPage, setCurrentPage] = useState(1)
  const [searchPage, setSearchPage] = useState(1)
  const [dateFilter, setDateFilter] = useState<'all' | 'today' | 'yesterday' | 'custom'>('all')
  const [customDateStart, setCustomDateStart] = useState('')
  const [customDateEnd, setCustomDateEnd] = useState('')
  const [showDatePicker, setShowDatePicker] = useState(false)
  const [retainedPage, setRetainedPage] = useState<{
    scope: string
    data: PaginatedResponse<Article>
  } | null>(null)
  const [pageOffsets, setPageOffsets] = useState<{
    scope: string
    offsets: Record<number, number>
  } | null>(null)

  const feedId = searchParams.get('feed')
  const categoryId = searchParams.get('category')
  const keywordId = searchParams.get('keyword_id')
  const isFavorite = searchParams.get('favorite') === 'true'
  const readFilter = (() => {
    const value = searchParams.get('read')
    return value === 'all' || value === 'read' || value === 'unread' ? value : 'unread'
  })()
  const readFilterValue = readFilter === 'all' ? undefined : readFilter === 'read'

  useEffect(() => {
    if (keywordId) {
      setSearchQuery('')
      setIsSearching(false)
      setSearchPage(1)
      setCurrentPage(1)
      setSelectedArticle(null)
    }
  }, [keywordId])

  // Calculate date range based on filter - returns ISO timestamps
  const getDateRange = () => {
    let dateStr = ''
    let endDateStr = ''
    
    if (dateFilter === 'today') {
      dateStr = getToday()
      endDateStr = dateStr
    } else if (dateFilter === 'yesterday') {
      dateStr = getYesterday()
      endDateStr = dateStr
    } else if (dateFilter === 'custom' && customDateStart) {
      dateStr = customDateStart
      endDateStr = customDateEnd || customDateStart
    }
    
    if (!dateStr) return { start: '', end: '' }
    
    // Convert to ISO timestamps with timezone
    return {
      start: getStartOfDay(dateStr),
      end: getEndOfDay(endDateStr)
    }
  }

  const articleFilters = ['articles', feedId, categoryId, keywordId, isFavorite, readFilterValue, sortBy, sortOrder, dateFilter, customDateStart, customDateEnd]
  const searchFilters = ['articles-search', searchQuery, feedId, categoryId, readFilterValue]
  const paginationScope = JSON.stringify(isSearching ? searchFilters : articleFilters)
  const articleOffset = pageOffsets?.scope === JSON.stringify(articleFilters)
    ? pageOffsets.offsets[currentPage] ?? (currentPage - 1) * PAGE_SIZE : (currentPage - 1) * PAGE_SIZE
  const searchOffset = pageOffsets?.scope === JSON.stringify(searchFilters)
    ? pageOffsets.offsets[searchPage] ?? (searchPage - 1) * PAGE_SIZE : (searchPage - 1) * PAGE_SIZE
  const articleQueryKey = [...articleFilters, currentPage, articleOffset]
  const searchQueryKey = [...searchFilters, searchPage, searchOffset]
  const listScope = JSON.stringify(isSearching ? searchQueryKey : articleQueryKey)

  const resetArticlePage = useCallback(() => {
    setRetainedPage(null)
    setPageOffsets(null)
    setCurrentPage(1)
    setSearchPage(1)
  }, [])

  useEffect(() => {
    resetArticlePage()
  }, [paginationScope, resetArticlePage])

  useEffect(() => {
    setRetainedPage(null)
  }, [listScope])

  const { data, isLoading } = useQuery({
    queryKey: articleQueryKey,
    queryFn: async () => {
      const params = new URLSearchParams()
      if (feedId) params.append('feed_id', feedId)
      if (categoryId) params.append('category_id', categoryId)
      if (keywordId) params.append('keyword_id', keywordId)
      if (isFavorite) params.append('is_favorite', 'true')
      if (readFilterValue !== undefined) params.append('is_read', String(readFilterValue))
      params.append('sort_by', sortBy)
      params.append('sort_order', sortOrder)
      params.append('page', currentPage.toString())
      params.append('page_size', PAGE_SIZE.toString())
      if (readFilter === 'unread') params.append('offset', articleOffset.toString())
      
      // Add date filter
      const dateRange = getDateRange()
      if (dateRange.start) params.append('date_from', dateRange.start)
      if (dateRange.end) params.append('date_to', dateRange.end)
      
      const response = await api.get<PaginatedResponse<Article>>(`/articles?${params}`)
      return response.data
    },
    enabled: !isSearching,
    refetchInterval: 30000,
  })

  const { data: searchData, isLoading: isSearchLoading } = useQuery({
    queryKey: searchQueryKey,
    queryFn: async () => {
      const params = new URLSearchParams()
      params.append('q', searchQuery)
      if (feedId) params.append('feed_id', feedId)
      if (categoryId) params.append('category_id', categoryId)
      if (readFilterValue !== undefined) params.append('is_read', String(readFilterValue))
      params.append('page', searchPage.toString())
      params.append('page_size', PAGE_SIZE.toString())
      if (readFilter === 'unread') params.append('offset', searchOffset.toString())
      
      const response = await api.get<PaginatedResponse<Article>>(`/articles/search?${params}`)
      return response.data
    },
    enabled: isSearching && searchQuery.length > 0,
    refetchInterval: 30000,
  })


  const updateArticle = useCallback((articleId: number, updates: Partial<Article>) => {
    const updatePage = (page: PaginatedResponse<Article> | undefined) => {
      if (!page?.items.some(article => article.id === articleId)) return page
      return {
        ...page,
        items: page.items.map(article => article.id === articleId ? { ...article, ...updates } : article),
      }
    }
    setRetainedPage(prev => prev ? { ...prev, data: updatePage(prev.data) ?? prev.data } : null)
    setSelectedArticle(prev => prev?.id === articleId ? { ...prev, ...updates } : prev)
    queryClient.setQueriesData<PaginatedResponse<Article>>({ queryKey: ['articles'] }, updatePage)
    queryClient.setQueriesData<PaginatedResponse<Article>>({ queryKey: ['articles-search'] }, updatePage)
  }, [queryClient])

  const markReadMutation = useMutation({
    mutationFn: async (articleId: number) => {
      await api.put(`/articles/${articleId}/read`)
    },
    onSuccess: (_, articleId) => {
      updateArticle(articleId, { is_read: true })
      queryClient.invalidateQueries({ queryKey: ['articles'] })
      queryClient.invalidateQueries({ queryKey: ['articles-search'] })
      queryClient.invalidateQueries({ queryKey: ['feeds'] })
      queryClient.invalidateQueries({ queryKey: ['categories'] })
      queryClient.invalidateQueries({ queryKey: ['keywords'] })
      queryClient.invalidateQueries({ queryKey: ['keyword-counts'] })
    },
    onError: (_, articleId) => {
      updateArticle(articleId, { is_read: false })
    },
  })

  const toggleFavoriteMutation = useMutation({
    mutationFn: async (articleId: number) => {
      const response = await api.put<{ is_favorite: boolean }>(`/articles/${articleId}/favorite`)
      return response.data
    },
    onSuccess: (data, articleId) => {
      updateArticle(articleId, { is_favorite: data.is_favorite })
      queryClient.invalidateQueries({ queryKey: ['articles'] })
      queryClient.invalidateQueries({ queryKey: ['articles-search'] })
    },
  })

  const translateMutation = useMutation({
    mutationFn: async ({ articleId, retranslate = false, retryUnknown = false }: { articleId: number; retranslate?: boolean; retryUnknown?: boolean }) => {
      const response = await api.post<{
        translation: string | null
        translation_status: TranslationStatus
        translation_error: string | null
        message: string
      }>(`/articles/${articleId}/translate?target_language=zh-CN&retranslate=${retranslate}&retry_unknown=${retryUnknown}`)
      return response.data
    },
    onSuccess: (data, { articleId }) => {
      updateArticle(articleId, {
        ...(data.translation != null ? { translation: data.translation } : {}),
        translation_status: data.translation_status || 'queued',
        translation_error: data.translation_error ?? null,
      })
      queryClient.invalidateQueries({ queryKey: ['articles'] })
      queryClient.invalidateQueries({ queryKey: ['articles-search'] })
      queryClient.invalidateQueries({ queryKey: ['keyword-counts'] })
    },
  })

  const summarizeMutation = useMutation({
    mutationFn: async (articleId: number) => {
      const response = await api.post<{ summary: string }>(`/articles/${articleId}/summarize`)
      return response.data
    },
    onSuccess: (data, articleId) => {
      updateArticle(articleId, { summary: data.summary })
      queryClient.invalidateQueries({ queryKey: ['articles'] })
      queryClient.invalidateQueries({ queryKey: ['keyword-counts'] })
    },
  })

  const markAllReadMutation = useMutation({
    mutationFn: async () => {
      await api.post('/articles/mark-all-read', {
        feed_id: feedId ? parseInt(feedId) : null,
        category_id: categoryId ? parseInt(categoryId) : null,
        keyword_id: keywordId ? parseInt(keywordId) : null,
      })
    },
    onSuccess: () => {
      resetArticlePage()
      queryClient.invalidateQueries({ queryKey: ['articles'] })
      queryClient.invalidateQueries({ queryKey: ['articles-search'] })
      queryClient.invalidateQueries({ queryKey: ['feeds'] })
      queryClient.invalidateQueries({ queryKey: ['categories'] })
      queryClient.invalidateQueries({ queryKey: ['keywords'] })
      queryClient.invalidateQueries({ queryKey: ['keyword-counts'] })
    },
  })

  const refreshFeedMutation = useMutation({
    mutationFn: async (id: number) => {
      await api.post(`/feeds/${id}/refresh`)
    },
    onSuccess: () => {
      resetArticlePage()
      queryClient.invalidateQueries({ queryKey: ['articles'] })
      queryClient.invalidateQueries({ queryKey: ['articles-search'] })
      queryClient.invalidateQueries({ queryKey: ['feeds'] })
      queryClient.invalidateQueries({ queryKey: ['keywords'] })
      queryClient.invalidateQueries({ queryKey: ['keyword-counts'] })
    },
  })

  const refreshAllMutation = useMutation({
    mutationFn: async (catId: number | null) => {
      const params = catId ? `?category_id=${catId}` : ''
      const response = await api.post<{ total: number; success: number; new_articles: number }>(`/feeds/refresh-all${params}`)
      return response.data
    },
    onSuccess: () => {
      resetArticlePage()
      queryClient.invalidateQueries({ queryKey: ['articles'] })
      queryClient.invalidateQueries({ queryKey: ['articles-search'] })
      queryClient.invalidateQueries({ queryKey: ['feeds'] })
      queryClient.invalidateQueries({ queryKey: ['categories'] })
      queryClient.invalidateQueries({ queryKey: ['keywords'] })
      queryClient.invalidateQueries({ queryKey: ['keyword-counts'] })
    },
  })

  const handleSelectArticle = async (article: Article) => {
    setSelectedArticle(article.is_read ? article : { ...article, is_read: true })
    if (!article.is_read) {
      if (readFilter === 'unread' && currentData) {
        // Keep this page's membership and order until the reader navigates or refreshes.
        setRetainedPage({
          scope: listScope,
          data: {
            ...currentData,
            items: currentData.items.map(item => item.id === article.id ? { ...item, is_read: true } : item),
          },
        })
      }
      markReadMutation.mutate(article.id)
    }
  }

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault()
    if (searchQuery.trim()) {
      if (keywordId) {
        const nextParams = new URLSearchParams(searchParams)
        nextParams.delete('keyword_id')
        setSearchParams(nextParams)
      }
      setIsSearching(true)
      setSearchPage(1)
    }
  }

  const clearSearch = () => {
    if (keywordId) {
      const nextParams = new URLSearchParams(searchParams)
      nextParams.delete('keyword_id')
      setSearchParams(nextParams)
    }
    setSearchQuery('')
    setIsSearching(false)
    setSearchPage(1)
  }

  const setReadFilter = (value: 'all' | 'unread' | 'read') => {
    resetArticlePage()
    const nextParams = new URLSearchParams(searchParams)
    if (value === 'unread') nextParams.delete('read')
    else nextParams.set('read', value)
    setSearchParams(nextParams)
    setCurrentPage(1)
    setSearchPage(1)
    articleListRef.current?.scrollTo({ top: 0 })
  }

  const toggleSortOrder = () => {
    setSortOrder(prev => prev === 'desc' ? 'asc' : 'desc')
    setCurrentPage(1)
  }

  const fetchedData = isSearching ? searchData : data
  const currentData = useMemo(() => {
    if (!retainedPage || retainedPage.scope !== listScope) return fetchedData
    const latestArticles = new Map(fetchedData?.items.map(article => [article.id, article]))
    return {
      ...retainedPage.data,
      items: retainedPage.data.items.map(article => {
        const latest = latestArticles.get(article.id)
        return latest ? { ...article, ...latest, is_read: article.is_read || latest.is_read } : article
      }),
    }
  }, [fetchedData, listScope, retainedPage])
  const articles = useMemo(() => currentData?.items || [], [currentData?.items])
  const loading = isSearching ? isSearchLoading : isLoading
  const totalPages = currentData?.total_pages || 1
  const page = isSearching ? searchPage : currentPage
  const setPage = isSearching ? setSearchPage : setCurrentPage
  const pageOffset = isSearching ? searchOffset : articleOffset

  useEffect(() => {
    if (currentData && page > totalPages) {
      setPageOffsets(prev => ({
        scope: paginationScope,
        offsets: {
          [totalPages]: prev?.scope === paginationScope && prev.offsets[totalPages] !== undefined
            ? prev.offsets[totalPages] : Math.max(0, pageOffset - (page - totalPages) * PAGE_SIZE),
        },
      }))
      setPage(totalPages)
    }
  }, [currentData, page, pageOffset, paginationScope, setPage, totalPages])

  const selectedArticleId = selectedArticle?.id
  const selectedTranslationStatus = selectedArticle ? getTranslationStatus(selectedArticle) : 'none'
  useEffect(() => {
    if (!selectedArticleId) return
    const latest = articles.find((article) => article.id === selectedArticleId)
    if (latest) {
      setSelectedArticle((prev) => prev ? { ...prev, ...latest } : latest)
    }
  }, [articles, selectedArticleId])

  useEffect(() => {
    if (!selectedArticleId || !isTranslationActive(selectedTranslationStatus)) {
      return
    }

    let cancelled = false
    let inFlight = false
    const interval = window.setInterval(async () => {
      if (inFlight) return
      inFlight = true
      try {
        // A retained read article is absent from unread responses, so poll its details.
        const response = await api.get<Article>(`/articles/${selectedArticleId}`)
        if (!cancelled) updateArticle(selectedArticleId, response.data)
      } catch {
        // Retry on the next tick without interrupting reading.
      } finally {
        inFlight = false
      }
    }, 5000)

    return () => {
      cancelled = true
      window.clearInterval(interval)
    }
  }, [updateArticle, selectedArticleId, selectedTranslationStatus])

  const goToPage = (newPage: number) => {
    if (newPage !== page && newPage >= 1 && newPage <= totalPages) {
      let offset = (newPage - 1) * PAGE_SIZE
      if (readFilter === 'unread') {
        // Read rows occupy space in the retained page but no longer occupy server offsets.
        offset = newPage > page
          ? pageOffset + articles.filter(article => !article.is_read).length + (newPage - page - 1) * PAGE_SIZE
          : (pageOffsets?.scope === paginationScope ? pageOffsets.offsets[newPage] : undefined)
            ?? Math.max(0, pageOffset - (page - newPage) * PAGE_SIZE)
      }
      setPageOffsets(prev => ({
        scope: paginationScope,
        offsets: {
          ...(prev?.scope === paginationScope ? Object.fromEntries(
            Object.entries(prev.offsets).filter(([number]) => Number(number) <= Math.min(page, newPage)),
          ) : {}),
          [newPage]: offset,
        },
      }))
      setPage(newPage)
      requestAnimationFrame(() => {
        articleListRef.current?.scrollTo({ top: 0 })
      })
    }
  }


  return (
    <div className="flex h-full">
      {/* Article List */}
      <div className={clsx(
        'border-r dark:border-gray-700 bg-white dark:bg-gray-800 overflow-y-auto',
        selectedArticle ? 'hidden md:block md:w-96' : 'w-full md:w-96'
      )} ref={articleListRef}>
        {/* Toolbar */}
        <div className="sticky top-0 bg-white dark:bg-gray-800 border-b dark:border-gray-700 p-3 space-y-2">
          {/* Search Bar */}
          <form onSubmit={handleSearch} className="flex gap-2">
            <div className="flex-1 relative">
              <input
                type="text"
                placeholder="搜索文章..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full pl-8 pr-8 py-1.5 text-sm border dark:border-gray-600 rounded bg-white dark:bg-gray-700 dark:text-white focus:outline-none focus:ring-1 focus:ring-primary-500"
              />
              <Search className="absolute left-2 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400" />
              {searchQuery && (
                <button
                  type="button"
                  onClick={clearSearch}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600 dark:hover:text-gray-300"
                >
                  <X className="w-4 h-4" />
                </button>
              )}
            </div>
            <button
              type="submit"
              disabled={!searchQuery.trim()}
              className="px-3 py-1.5 text-sm bg-primary-600 text-white rounded hover:bg-primary-700 disabled:opacity-50"
            >
              搜索
            </button>
          </form>

          <div className="flex items-center gap-1 border-b border-gray-200 dark:border-gray-700" role="tablist" aria-label="文章阅读状态">
            {([
              ['all', '所有'],
              ['unread', '未读'],
              ['read', '已读'],
            ] as const).map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={readFilter === value}
                onClick={() => setReadFilter(value)}
                className={clsx(
                  'px-3 py-1.5 text-xs border-b-2 -mb-px transition-colors',
                  readFilter === value
                    ? 'border-primary-500 text-primary-600 dark:text-primary-400 font-medium'
                    : 'border-transparent text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200'
                )}
              >
                {label}
              </button>
            ))}
          </div>
          
          {/* Actions Bar */}
          <div className="flex items-center gap-2 flex-wrap">
            <div className="flex items-center gap-1">
              <button
                onClick={() => {
                  if (feedId) {
                    refreshFeedMutation.mutate(parseInt(feedId))
                  } else if (categoryId) {
                    refreshAllMutation.mutate(parseInt(categoryId))
                  } else if (!isFavorite) {
                    refreshAllMutation.mutate(null)
                  }
                }}
                disabled={refreshFeedMutation.isPending || refreshAllMutation.isPending || isFavorite}
                className="p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded disabled:opacity-50 dark:text-gray-300"
                title={feedId ? "同步订阅源" : categoryId ? "同步该分类所有订阅" : "同步所有订阅"}
              >
                <RefreshCw className={clsx("w-4 h-4", (refreshFeedMutation.isPending || refreshAllMutation.isPending) && "animate-spin")} />
              </button>
              <button
                onClick={() => markAllReadMutation.mutate()}
                disabled={markAllReadMutation.isPending}
                className="p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded dark:text-gray-300"
                title="全部标记已读"
              >
                <Check className="w-4 h-4" />
              </button>
            </div>
            
            {/* Sort Controls */}
            {!isSearching && (
              <>
                <div className="flex items-center gap-1">
                  <select
                    value={sortBy}
                    onChange={(e) => { setSortBy(e.target.value as typeof sortBy); setCurrentPage(1) }}
                    className="text-xs border dark:border-gray-600 rounded px-2 py-1 bg-white dark:bg-gray-700 dark:text-gray-200"
                  >
                    <option value="published_at">发布时间</option>
                    <option value="created_at">抓取时间</option>
                    <option value="title">标题</option>
                  </select>
                  <button
                    onClick={toggleSortOrder}
                    className="p-1.5 hover:bg-gray-100 dark:hover:bg-gray-700 rounded dark:text-gray-300"
                    title={sortOrder === 'desc' ? '降序' : '升序'}
                  >
                    {sortOrder === 'desc' ? <SortDesc className="w-4 h-4" /> : <SortAsc className="w-4 h-4" />}
                  </button>
                </div>
                
                {/* Date Filter */}
                <div className="flex items-center gap-1 relative">
                  <button
                    onClick={() => { setDateFilter(dateFilter === 'today' ? 'all' : 'today'); setCurrentPage(1) }}
                    className={clsx(
                      'px-2 py-1 text-xs rounded transition-colors whitespace-nowrap',
                      dateFilter === 'today' 
                        ? 'bg-primary-600 text-white' 
                        : 'bg-gray-100 dark:bg-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-gray-600'
                    )}
                  >
                    今天
                  </button>
                  <button
                    onClick={() => { setDateFilter(dateFilter === 'yesterday' ? 'all' : 'yesterday'); setCurrentPage(1) }}
                    className={clsx(
                      'px-2 py-1 text-xs rounded transition-colors whitespace-nowrap',
                      dateFilter === 'yesterday' 
                        ? 'bg-primary-600 text-white' 
                        : 'bg-gray-100 dark:bg-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-gray-600'
                    )}
                  >
                    昨天
                  </button>
                  <button
                    onClick={() => setShowDatePicker(!showDatePicker)}
                    className={clsx(
                      'p-1.5 rounded transition-colors',
                      dateFilter === 'custom' 
                        ? 'bg-primary-600 text-white' 
                        : 'hover:bg-gray-100 dark:hover:bg-gray-700 dark:text-gray-300'
                    )}
                    title="自定义日期"
                  >
                    <Calendar className="w-4 h-4" />
                  </button>
                  
                  {/* Date Picker Dropdown */}
                  {showDatePicker && (
                    <div className="absolute top-full right-0 mt-1 p-3 bg-white dark:bg-gray-800 border dark:border-gray-700 rounded-lg shadow-lg z-10 min-w-[200px]">
                      <div className="space-y-2">
                        <div>
                          <label className="block text-xs text-gray-500 dark:text-gray-400 mb-1">开始日期</label>
                          <input
                            type="date"
                            value={customDateStart}
                            onChange={(e) => setCustomDateStart(e.target.value)}
                            className="w-full px-2 py-1 text-sm border dark:border-gray-600 rounded bg-white dark:bg-gray-700 dark:text-white"
                          />
                        </div>
                        <div>
                          <label className="block text-xs text-gray-500 dark:text-gray-400 mb-1">结束日期</label>
                          <input
                            type="date"
                            value={customDateEnd}
                            onChange={(e) => setCustomDateEnd(e.target.value)}
                            className="w-full px-2 py-1 text-sm border dark:border-gray-600 rounded bg-white dark:bg-gray-700 dark:text-white"
                          />
                        </div>
                        <div className="flex gap-2 pt-1">
                          <button
                            onClick={() => {
                              if (customDateStart) {
                                setDateFilter('custom')
                                setCurrentPage(1)
                              }
                              setShowDatePicker(false)
                            }}
                            disabled={!customDateStart}
                            className="flex-1 px-2 py-1 text-xs bg-primary-600 text-white rounded hover:bg-primary-700 disabled:opacity-50"
                          >
                            确定
                          </button>
                          <button
                            onClick={() => setShowDatePicker(false)}
                            className="px-2 py-1 text-xs border dark:border-gray-600 rounded hover:bg-gray-100 dark:hover:bg-gray-700 dark:text-gray-300"
                          >
                            取消
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              </>
            )}
            
            <span className="text-sm text-gray-500 dark:text-gray-400 ml-auto">
              {isSearching && <span className="text-primary-600 dark:text-primary-400 mr-1">搜索结果:</span>}
              {currentData?.total || 0} 篇文章
            </span>
          </div>
        </div>

        {/* List */}
        {markReadMutation.isError && <p role="alert" className="p-3 text-sm text-red-600">{getApiErrorMessage(markReadMutation.error, '标记已读失败，请重试')}</p>}
        {loading ? (
          <div className="p-4 text-center text-gray-500 dark:text-gray-400">加载中...</div>
        ) : articles.length === 0 ? (
          <div className="p-4 text-center text-gray-500 dark:text-gray-400">暂无文章</div>
        ) : (
          <>
            <div className="divide-y dark:divide-gray-700">
              {articles.map((article) => (
                <div
                  key={article.id}
                  className={clsx(
                    'p-4 hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors',
                    selectedArticle?.id === article.id && 'bg-primary-50 dark:bg-primary-900/30',
                    !article.is_read && 'bg-white dark:bg-gray-800',
                    article.is_read && 'bg-gray-50 dark:bg-gray-800/50'
                  )}
                >
                  <div className="flex items-start gap-2">
                    <div 
                      className="flex-1 min-w-0 cursor-pointer"
                      onClick={() => handleSelectArticle(article)}
                    >
                      <div className="flex items-center gap-2">
                        <h3 className={clsx(
                          'text-sm truncate flex-1',
                          !article.is_read ? 'font-semibold text-gray-900 dark:text-white' : 'text-gray-600 dark:text-gray-400'
                        )}>
                          {getDisplayTitle(article)}
                        </h3>
                        {(() => {
                          const translationStatus = getTranslationStatus(article)
                          if (translationStatus === 'none') return null
                          return (
                            <span
                              className={clsx(
                                'inline-flex items-center gap-1 flex-shrink-0 h-5 px-1.5 border rounded text-[10px] leading-none',
                                getTranslationStatusClass(translationStatus)
                              )}
                              title={article.translation_error || getTranslationStatusText(translationStatus)}
                            >
                              {translationStatus === 'translating' && <Loader2 className="w-3 h-3 animate-spin" />}
                              {getTranslationStatusText(translationStatus)}
                            </span>
                          )
                        })()}
                      </div>
                      <p className="text-xs text-gray-500 dark:text-gray-400 mt-1 line-clamp-2">
                        {stripHtml(article.summary || article.content)?.slice(0, 150)}
                      </p>
                      <div className="flex items-center gap-2 mt-2 text-xs text-gray-400 dark:text-gray-500">
                        <span>{new Date(article.published_at).toLocaleString('zh-CN', { 
                          year: 'numeric', 
                          month: '2-digit', 
                          day: '2-digit',
                          hour: '2-digit',
                          minute: '2-digit'
                        })}</span>
                        {article.feed_title && <span className="truncate max-w-[120px]" title={article.feed_title}>· {article.feed_title}</span>}
                        {article.author && <span>· {article.author}</span>}
                      </div>
                    </div>
                    <button
                      onClick={(e) => {
                        e.stopPropagation()
                        toggleFavoriteMutation.mutate(article.id)
                      }}
                      className="p-1.5 hover:bg-gray-200 dark:hover:bg-gray-600 rounded flex-shrink-0"
                      title={article.is_favorite ? '取消收藏' : '收藏'}
                    >
                      <Star className={clsx(
                        'w-4 h-4',
                        article.is_favorite ? 'text-yellow-500 fill-yellow-500' : 'text-gray-300 dark:text-gray-500 hover:text-yellow-400'
                      )} />
                    </button>
                  </div>
                </div>
              ))}
            </div>
            
            {/* Pagination */}
            {totalPages > 1 && (
              <div className="sticky bottom-0 bg-white dark:bg-gray-800 border-t dark:border-gray-700 p-3 flex items-center justify-center gap-2">
                <button
                  onClick={() => goToPage(1)}
                  disabled={page === 1}
                  className="px-2 py-1 text-xs border dark:border-gray-600 rounded hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50 disabled:cursor-not-allowed dark:text-gray-300"
                >
                  首页
                </button>
                <button
                  onClick={() => goToPage(page - 1)}
                  aria-label="上一页"
                  disabled={page === 1}
                  className="p-1 border dark:border-gray-600 rounded hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50 disabled:cursor-not-allowed dark:text-gray-300"
                >
                  <ChevronLeft className="w-4 h-4" />
                </button>
                <span className="text-sm text-gray-600 dark:text-gray-400 px-2">
                  {page} / {totalPages}
                </span>
                <button
                  onClick={() => goToPage(page + 1)}
                  aria-label="下一页"
                  disabled={page === totalPages}
                  className="p-1 border dark:border-gray-600 rounded hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50 disabled:cursor-not-allowed dark:text-gray-300"
                >
                  <ChevronRight className="w-4 h-4" />
                </button>
                <button
                  onClick={() => goToPage(totalPages)}
                  disabled={page === totalPages}
                  className="px-2 py-1 text-xs border dark:border-gray-600 rounded hover:bg-gray-100 dark:hover:bg-gray-700 disabled:opacity-50 disabled:cursor-not-allowed dark:text-gray-300"
                >
                  末页
                </button>
              </div>
            )}
          </>
        )}
      </div>


      {/* Article Detail */}
      <div className={clsx(
        'flex-1 overflow-y-auto bg-white dark:bg-gray-800',
        selectedArticle ? 'block' : 'hidden md:block'
      )}>
        {selectedArticle ? (
          <>
            <div className="sticky top-0 bg-white dark:bg-gray-800 border-b dark:border-gray-700 p-3 flex items-center gap-2">
                <button
                  onClick={() => setSelectedArticle(null)}
                  className="md:hidden p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded dark:text-gray-200"
                >
                  ← 返回
                </button>
                <div className="ml-auto flex items-center gap-1">
                  {(() => {
                    const translationStatus = getTranslationStatus(selectedArticle)
                    const translationBusy = translateMutation.isPending || (translationStatus === 'queued' || translationStatus === 'translating')
                    const translatedData = parseTranslation(selectedArticle.translation)
                    const hasTranslatedContent = translatedData.content && translatedData.content.trim() !== ''

                    // 按钮文本逻辑：
                    // - 如果正在翻译：显示状态文本
                    // - 如果翻译失败：显示"重新翻译"
                    // - 如果只翻译了标题（没有正文）：显示"翻译正文"
                    // - 如果已完成：显示"重新翻译"
                    // - 否则：显示"翻译"
                    let buttonTitle = '翻译'
                    if (translationBusy) {
                      buttonTitle = getTranslationStatusText(translationStatus)
                    } else if (translationStatus === 'failed') {
                      buttonTitle = '继续翻译'
                    } else if (translationStatus === 'completed' && !hasTranslatedContent) {
                      buttonTitle = '翻译正文'
                    } else if (translationStatus === 'completed') {
                      buttonTitle = '重新翻译'
                    }

                    return (
                      <button
                        onClick={() => translateMutation.mutate({ articleId: selectedArticle.id, retranslate: translationStatus === 'completed' && Boolean(hasTranslatedContent) })}
                        disabled={translationBusy}
                        className="p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded text-purple-600 dark:text-purple-400 disabled:opacity-50"
                        title={buttonTitle}
                      >
                        {translationBusy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Languages className="w-4 h-4" />}
                      </button>
                    )
                  })()}
                  <button
                    onClick={() => summarizeMutation.mutate(selectedArticle.id)}
                    disabled={summarizeMutation.isPending}
                    className="p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded text-green-600 dark:text-green-400 disabled:opacity-50"
                    title="AI 整理"
                  >
                    {summarizeMutation.isPending ? <Loader2 className="w-4 h-4 animate-spin" /> : <FileText className="w-4 h-4" />}
                  </button>
                  {selectedArticle.link && (
                    <a
                      href={safeExternalUrl(selectedArticle.link)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded dark:text-gray-300"
                      title="打开原文"
                    >
                      <ExternalLink className="w-4 h-4" />
                    </a>
                  )}
                </div>
            </div>
            {translateMutation.isError && <p role="alert" className="p-3 text-sm text-red-600">{getApiErrorMessage(translateMutation.error, '翻译请求失败')}</p>}
            {selectedArticle.translation_status === 'failed' && (
              <div className="p-3 text-sm text-red-700 dark:text-red-300">
                <p>{selectedArticle.translation_error}</p>
                <button disabled={translateMutation.isPending}
                  onClick={() => translateMutation.mutate({ articleId: selectedArticle.id, retryUnknown: true })}
                  className="mt-2 px-3 py-1 border rounded disabled:opacity-50">
                  重试未确认分段（可能重复计费）
                </button>
              </div>
            )}
            <article className="p-6 max-w-3xl mx-auto">
                {(() => {
                  const translatedData = parseTranslation(selectedArticle.translation)
                  const hasTranslatedContent = translatedData.content && translatedData.content.trim() !== ''
                  const hasTranslatedTitle = translatedData.title && translatedData.title.trim() !== ''
                  const showingTranslation = selectedArticle.translation && showTranslation && (hasTranslatedTitle || hasTranslatedContent)
                  const translationStatus = getTranslationStatus(selectedArticle)

                  return (
                    <>
                      <h1 className="text-2xl font-bold text-gray-900 dark:text-white mb-4">
                        {showingTranslation && hasTranslatedTitle ? translatedData.title : selectedArticle.title}
                      </h1>
                      <div className="flex items-center gap-4 text-sm text-gray-500 dark:text-gray-400 mb-6">
                        <span>{new Date(selectedArticle.published_at).toLocaleString()}</span>
                        {selectedArticle.author && <span>作者: {selectedArticle.author}</span>}
                      </div>
                      {translationStatus !== 'none' && (
                        <div
                          className={clsx(
                            'mb-4 inline-flex max-w-full items-center gap-2 rounded border px-2 py-1 text-xs',
                            getTranslationStatusClass(translationStatus)
                          )}
                        >
                          {isTranslationActive(translationStatus) && <Loader2 className="w-3 h-3 animate-spin flex-shrink-0" />}
                          <span className="flex-shrink-0">{getTranslationStatusText(translationStatus)}</span>
                          {translationStatus === 'failed' && selectedArticle.translation_error && (
                            <span className="truncate" title={selectedArticle.translation_error}>
                              {selectedArticle.translation_error}
                            </span>
                          )}
                        </div>
                      )}
                      {selectedArticle.summary && (
                        <div className="mb-6 p-4 bg-green-50 dark:bg-green-900/30 rounded-lg">
                          <h3 className="text-sm font-semibold text-green-700 dark:text-green-400 mb-2">AI 整理</h3>
                          <div className="text-gray-700 dark:text-gray-300 prose prose-sm dark:prose-invert max-w-none whitespace-pre-wrap">
                            {selectedArticle.summary}
                          </div>
                        </div>
                      )}
                      {/* 只有当标题和正文都有翻译时，才显示译文/原文切换按钮 */}
                      {selectedArticle.translation && hasTranslatedTitle && hasTranslatedContent && (
                        <div className="mb-4 flex gap-2">
                          <button
                            onClick={() => setShowTranslation(true)}
                            className={clsx(
                              'px-3 py-1 text-sm rounded',
                              showTranslation ? 'bg-primary-600 text-white' : 'bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-300 dark:hover:bg-gray-600'
                            )}
                          >
                            译文
                          </button>
                          <button
                            onClick={() => setShowTranslation(false)}
                            className={clsx(
                              'px-3 py-1 text-sm rounded',
                              !showTranslation ? 'bg-primary-600 text-white' : 'bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-300 dark:hover:bg-gray-600'
                            )}
                          >
                            原文
                          </button>
                        </div>
                      )}
                      {/* 如果只翻译了标题，显示提示 */}
                      {selectedArticle.translation && hasTranslatedTitle && !hasTranslatedContent && (
                        <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-900/30 border border-blue-200 dark:border-blue-800 rounded text-sm text-blue-700 dark:text-blue-300">
                          💡 当前仅翻译了标题，正文显示原文。点击右上角 <Languages className="w-3 h-3 inline mx-1" /> 按钮可翻译全文。
                        </div>
                      )}
                      {showingTranslation && hasTranslatedContent ? (
                        <div
                          className="prose prose-sm dark:prose-invert max-w-none dark:text-gray-200"
                          dangerouslySetInnerHTML={{
                            __html: sanitizeHtml(translatedData.content)
                          }}
                        />
                      ) : (
                        <div
                          className="prose prose-sm dark:prose-invert max-w-none dark:text-gray-200"
                          dangerouslySetInnerHTML={{
                            __html: sanitizeHtml(selectedArticle.full_content || selectedArticle.content || '')
                          }}
                        />
                      )}
                    </>
                  )
                })()}
            </article>
          </>
        ) : (
          <div className="h-full flex items-center justify-center p-8 text-center">
            <div>
              <FileText className="w-12 h-12 mx-auto mb-3 text-gray-300 dark:text-gray-600" />
              <h2 className="text-base font-medium text-gray-700 dark:text-gray-200">选择一篇文章</h2>
              <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">左侧列表会保持可见，内容将在这里打开</p>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
