import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Article, PaginatedResponse } from '@/types'
import HomePage from './HomePage'

const mocked = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn() }))
vi.mock('@/services/api', () => ({ default: mocked }))

let articles: Article[]
const clients: QueryClient[] = []

beforeEach(() => {
  vi.clearAllMocks()
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  articles = Array.from({ length: 61 }, (_, index): Article => ({
    id: index + 1, feed_id: 1, feed_title: '测试订阅', title: `文章 ${index + 1}`,
    link: `https://example.com/${index + 1}`, content: `<p>正文 ${index + 1}</p>`,
    full_content: null, summary: null, translation: null, translation_status: 'none',
    translation_error: null, translation_started_at: null, translation_completed_at: null,
    author: null, published_at: '2026-11-10T00:00:00Z', is_read: false, is_favorite: false,
  }))
  mocked.get.mockImplementation(async (path: string) => {
    const url = new URL(path, 'https://example.com')
    const articleId = url.pathname.match(/^\/articles\/(\d+)$/)?.[1]
    if (articleId) return { data: { ...articles.find(article => article.id === Number(articleId)) } }
    if (url.pathname !== '/articles' && url.pathname !== '/articles/search') throw new Error(`Unexpected GET: ${path}`)
    let filtered = articles.filter(article => {
      const read = url.searchParams.get('is_read')
      const feed = url.searchParams.get('feed_id')
      return (read === null || article.is_read === (read === 'true')) && (!feed || article.feed_id === Number(feed))
    })
    if (url.pathname === '/articles/search') {
      filtered = filtered.filter(article => article.title.includes(url.searchParams.get('q') || ''))
    }
    const page = Number(url.searchParams.get('page') || '1')
    const pageSize = Number(url.searchParams.get('page_size') || '30')
    const offset = Number(url.searchParams.get('offset') ?? (page - 1) * pageSize)
    return { data: {
      items: filtered.slice(offset, offset + pageSize).map(article => ({ ...article })),
      total: filtered.length, page, page_size: pageSize,
      total_pages: Math.max(1, page - 1 + Math.ceil(Math.max(0, filtered.length - offset) / pageSize)),
    } }
  })
  mocked.put.mockImplementation(async (path: string) => {
    const [, id, action] = path.match(/^\/articles\/(\d+)\/(read|favorite)$/) || []
    const article = articles.find(item => item.id === Number(id))!
    if (action === 'read') article.is_read = true
    if (action === 'favorite') article.is_favorite = !article.is_favorite
    return { data: { is_favorite: article.is_favorite } }
  })
  mocked.post.mockImplementation(async (path: string) => {
    if (path === '/articles/mark-all-read') articles.forEach(article => { article.is_read = true })
    const id = path.match(/^\/articles\/(\d+)\/translate/)?.[1]
    if (id) {
      articles.find(article => article.id === Number(id))!.translation_status = 'queued'
      return { data: { translation: null, translation_status: 'queued', translation_error: null } }
    }
    return { data: {} }
  })
})

afterEach(() => {
  cleanup()
  clients.forEach(client => client.clear())
  clients.length = 0
})

function show(initialEntry = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 300000 } } })
  clients.push(client)
  return {
    client,
    ...render(<QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[initialEntry]}><HomePage /></MemoryRouter>
    </QueryClientProvider>),
  }
}

const row = (name: string) => screen.getByRole('heading', { level: 3, name })
const rowTitles = () => screen.getAllByRole('heading', { level: 3 }).map(heading => heading.textContent)

async function openFirstArticle() {
  fireEvent.click(await screen.findByRole('heading', { level: 3, name: '文章 1' }))
  await waitFor(() => expect(articles[0].is_read).toBe(true))
}

it('keeps the unread page in place after reading, background refetches and favoriting', async () => {
  const { client } = show()
  expect(screen.getByRole('tab', { name: '未读' }).getAttribute('aria-selected')).toBe('true')
  await screen.findByRole('heading', { level: 3, name: '文章 1' })
  const originalTitles = rowTitles()
  await openFirstArticle()
  await act(async () => { await client.invalidateQueries({ queryKey: ['articles'] }) })

  const serverPage = client.getQueriesData<PaginatedResponse<Article>>({ queryKey: ['articles'] })[0][1]!
  expect(serverPage.items.some(article => article.id === 1)).toBe(false)
  expect(rowTitles()).toEqual(originalTitles)
  expect(row('文章 1').className).not.toContain('font-semibold')
  expect(screen.getByText('61 篇文章')).toBeTruthy()
  expect(screen.getByRole('heading', { level: 1, name: '文章 1' })).toBeTruthy()

  fireEvent.click(screen.getAllByRole('button', { name: '收藏' })[0])
  await waitFor(() => expect(screen.getByRole('button', { name: '取消收藏' })).toBeTruthy())
  await act(async () => { await client.invalidateQueries({ queryKey: ['articles'] }) })
  expect(rowTitles()).toEqual(originalTitles)

  fireEvent.click(row('文章 2'))
  await waitFor(() => expect(articles[1].is_read).toBe(true))
  await act(async () => { await client.invalidateQueries({ queryKey: ['articles'] }) })
  expect(rowTitles()).toEqual(originalTitles)
  fireEvent.click(row('文章 1'))
  expect(mocked.put.mock.calls.filter(([path]) => path === '/articles/1/read')).toHaveLength(1)
})

it('reapplies the unread filter on an explicit refresh and keeps the article open', async () => {
  show('/?feed=1')
  await openFirstArticle()
  fireEvent.click(screen.getByRole('button', { name: '同步订阅源' }))
  await waitFor(() => expect(screen.queryByRole('heading', { level: 3, name: '文章 1' })).toBeNull())
  expect(screen.getByRole('heading', { level: 1, name: '文章 1' })).toBeTruthy()
  expect(screen.getByText('60 篇文章')).toBeTruthy()
})

it('releases the retained page on pagination and does not restore read rows when returning', async () => {
  show()
  await openFirstArticle()
  fireEvent.click(screen.getByRole('button', { name: '下一页' }))
  await screen.findByRole('heading', { level: 3, name: '文章 31' })
  expect(screen.getByText('2 / 3')).toBeTruthy()
  expect(screen.queryByRole('heading', { level: 3, name: '文章 1' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '下一页' }))
  await screen.findByRole('heading', { level: 3, name: '文章 61' })
  expect(screen.getByText('3 / 3')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '上一页' }))
  await screen.findByRole('heading', { level: 3, name: '文章 31' })
  fireEvent.click(screen.getByRole('button', { name: '首页' }))
  await screen.findByRole('heading', { level: 3, name: '文章 2' })
  expect(screen.queryByRole('heading', { level: 3, name: '文章 1' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '下一页' }))
  await screen.findByRole('heading', { level: 3, name: '文章 32' })
  expect(screen.getByText('2 / 2')).toBeTruthy()
})

it('clears the snapshot when switching tabs and still shows the article under read and all', async () => {
  show()
  await openFirstArticle()
  fireEvent.click(screen.getByRole('tab', { name: '已读' }))
  await screen.findByRole('heading', { level: 3, name: '文章 1' })
  expect(screen.getByText('1 篇文章')).toBeTruthy()
  fireEvent.click(screen.getByRole('tab', { name: '所有' }))
  await screen.findByRole('heading', { level: 3, name: '文章 1' })
  expect(screen.getByText('61 篇文章')).toBeTruthy()
  fireEvent.click(screen.getByRole('tab', { name: '未读' }))
  await screen.findByRole('heading', { level: 3, name: '文章 2' })
  expect(screen.queryByRole('heading', { level: 3, name: '文章 1' })).toBeNull()
})

it('also retains unread search results until the list is refreshed', async () => {
  const { client } = show()
  await screen.findByRole('heading', { level: 3, name: '文章 1' })
  fireEvent.change(screen.getByPlaceholderText('搜索文章...'), { target: { value: '文章' } })
  fireEvent.click(screen.getByRole('button', { name: '搜索' }))
  await screen.findByText('搜索结果:')
  await openFirstArticle()
  await act(async () => { await client.invalidateQueries({ queryKey: ['articles-search'] }) })
  expect(row('文章 1')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '同步所有订阅' }))
  await waitFor(() => expect(screen.queryByRole('heading', { level: 3, name: '文章 1' })).toBeNull())
})

it('keeps the last unread article reachable when reading collapses the server page count', async () => {
  articles = articles.slice(0, 31)
  show()
  await openFirstArticle()
  fireEvent.click(screen.getByRole('button', { name: '下一页' }))
  await screen.findByRole('heading', { level: 3, name: '文章 31' })
  expect(screen.getByText('2 / 2')).toBeTruthy()
  expect(screen.getByText('30 篇文章')).toBeTruthy()
})

it('restores unread styling after a failed read request and lets the reader retry', async () => {
  mocked.put.mockRejectedValueOnce(new Error('标记已读失败，请重试'))
  show()
  fireEvent.click(await screen.findByRole('heading', { level: 3, name: '文章 1' }))
  expect(await screen.findByRole('alert')).toBeTruthy()
  expect(row('文章 1').className).toContain('font-semibold')
  expect(articles[0].is_read).toBe(false)
  fireEvent.click(row('文章 1'))
  await waitFor(() => expect(articles[0].is_read).toBe(true))
  expect(row('文章 1')).toBeTruthy()
})

it('updates translation details even after the retained article leaves the server unread results', async () => {
  const intervals = vi.spyOn(window, 'setInterval')
  const { client } = show()
  await openFirstArticle()
  await act(async () => { await client.invalidateQueries({ queryKey: ['articles'] }) })
  fireEvent.click(screen.getByRole('button', { name: '翻译' }))
  await waitFor(() => expect(screen.getByRole('button', { name: '待翻译' })).toBeTruthy())
  articles[0].translation = JSON.stringify({ title: '翻译后的标题', content: '<p>翻译后的正文</p>' })
  articles[0].translation_status = 'completed'
  const poll = intervals.mock.calls.find(([, delay]) => delay === 5000)![0] as () => Promise<void>
  await act(async () => { await poll() })
  expect(row('翻译后的标题')).toBeTruthy()
  expect(screen.getByRole('heading', { level: 1, name: '翻译后的标题' })).toBeTruthy()
  expect(screen.getByText('翻译后的正文')).toBeTruthy()
})

it('drops retained rows after remounting and allows explicitly marking all articles read', async () => {
  const view = show()
  await openFirstArticle()
  view.unmount()
  show()
  await screen.findByRole('heading', { level: 3, name: '文章 2' })
  expect(screen.queryByRole('heading', { level: 3, name: '文章 1' })).toBeNull()
  fireEvent.click(row('文章 2'))
  await waitFor(() => expect(articles[1].is_read).toBe(true))
  fireEvent.click(screen.getByRole('button', { name: '全部标记已读' }))
  expect(await screen.findByText('暂无文章')).toBeTruthy()
})
