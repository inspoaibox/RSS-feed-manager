import { getApiErrorMessage } from '@/utils/apiError'
import { Languages, FileText, ExternalLink, Loader2 } from 'lucide-react'
import type { UseMutationResult } from '@tanstack/react-query'
import { sanitizeHtml } from '@/utils/sanitizeHtml'
import { safeExternalUrl } from '@/utils/safeExternalUrl'
import type { Article, TranslationStatus } from '@/types'
import {
  parseTranslation,
  getTranslationStatus,
  isTranslationActive,
  getTranslationStatusText,
  getTranslationStatusClass,
} from '@/utils/articleHelpers'
import clsx from 'clsx'

interface TranslateMutationVars {
  articleId: number
  retranslate?: boolean
  retryUnknown?: boolean
}

interface TranslateMutationData {
  translation: string | null
  translation_status: TranslationStatus
  translation_error: string | null
  message: string
}

interface ArticleDetailProps {
  article: Article
  showTranslation: boolean
  setShowTranslation: (value: boolean) => void
  onClose: () => void
  translateMutation: UseMutationResult<TranslateMutationData, unknown, TranslateMutationVars>
  summarizeMutation: UseMutationResult<{ summary: string }, unknown, number>
}

export function ArticleDetail({
  article,
  showTranslation,
  setShowTranslation,
  onClose,
  translateMutation,
  summarizeMutation,
}: ArticleDetailProps) {
  const translationStatus = getTranslationStatus(article)
  const translationBusy = translateMutation.isPending || isTranslationActive(translationStatus)
  const translatedData = parseTranslation(article.translation)
  const hasTranslatedContent = Boolean(translatedData.content?.trim())
  const hasTranslatedTitle = Boolean(translatedData.title?.trim())
  const showingTranslation = article.translation && showTranslation && (hasTranslatedTitle || hasTranslatedContent)

  let translateButtonTitle = '翻译'
  if (translationBusy) {
    translateButtonTitle = getTranslationStatusText(translationStatus)
  } else if (translationStatus === 'failed') {
    translateButtonTitle = '继续翻译'
  } else if (translationStatus === 'completed' && !hasTranslatedContent) {
    translateButtonTitle = '翻译正文'
  } else if (translationStatus === 'completed') {
    translateButtonTitle = '重新翻译'
  }

  return (
    <>
      <div className="sticky top-0 bg-white dark:bg-gray-800 border-b dark:border-gray-700 p-3 flex items-center gap-2">
        <button
          onClick={onClose}
          className="md:hidden p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded dark:text-gray-200"
        >
          ← 返回
        </button>
        <div className="ml-auto flex items-center gap-1">
          <button
            onClick={() => translateMutation.mutate({
              articleId: article.id,
              retranslate: translationStatus === 'completed' && Boolean(hasTranslatedContent),
            })}
            disabled={translationBusy}
            className="p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded text-purple-600 dark:text-purple-400 disabled:opacity-50"
            title={translateButtonTitle}
          >
            {translationBusy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Languages className="w-4 h-4" />}
          </button>
          <button
            onClick={() => summarizeMutation.mutate(article.id)}
            disabled={summarizeMutation.isPending}
            className="p-2 hover:bg-gray-100 dark:hover:bg-gray-700 rounded text-green-600 dark:text-green-400 disabled:opacity-50"
            title="AI 整理"
          >
            {summarizeMutation.isPending ? <Loader2 className="w-4 h-4 animate-spin" /> : <FileText className="w-4 h-4" />}
          </button>
          {article.link && (
            <a
              href={safeExternalUrl(article.link)}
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

      {translateMutation.isError && (
        <p role="alert" className="p-3 text-sm text-red-600">
          {getApiErrorMessage(translateMutation.error, '翻译请求失败')}
        </p>
      )}
      {article.translation_status === 'failed' && (
        <div className="p-3 text-sm text-red-700 dark:text-red-300">
          <p>{article.translation_error}</p>
          <button
            disabled={translateMutation.isPending}
            onClick={() => translateMutation.mutate({ articleId: article.id, retryUnknown: true })}
            className="mt-2 px-3 py-1 border rounded disabled:opacity-50"
          >
            重试未确认分段（可能重复计费）
          </button>
        </div>
      )}

      <article className="p-6 max-w-3xl mx-auto">
        <h1 className="text-2xl font-bold text-gray-900 dark:text-white mb-4">
          {showingTranslation && hasTranslatedTitle ? translatedData.title : article.title}
        </h1>
        <div className="flex items-center gap-4 text-sm text-gray-500 dark:text-gray-400 mb-6">
          <span>{new Date(article.published_at).toLocaleString()}</span>
          {article.author && <span>作者: {article.author}</span>}
        </div>

        {translationStatus !== 'none' && (
          <div className={clsx(
            'mb-4 inline-flex max-w-full items-center gap-2 rounded border px-2 py-1 text-xs',
            getTranslationStatusClass(translationStatus)
          )}>
            {isTranslationActive(translationStatus) && <Loader2 className="w-3 h-3 animate-spin flex-shrink-0" />}
            <span className="flex-shrink-0">{getTranslationStatusText(translationStatus)}</span>
            {translationStatus === 'failed' && article.translation_error && (
              <span className="truncate" title={article.translation_error}>
                {article.translation_error}
              </span>
            )}
          </div>
        )}

        {article.summary && (
          <div className="mb-6 p-4 bg-green-50 dark:bg-green-900/30 rounded-lg">
            <h3 className="text-sm font-semibold text-green-700 dark:text-green-400 mb-2">AI 整理</h3>
            <div className="text-gray-700 dark:text-gray-300 prose prose-sm dark:prose-invert max-w-none whitespace-pre-wrap">
              {article.summary}
            </div>
          </div>
        )}

        {article.translation && hasTranslatedTitle && hasTranslatedContent && (
          <div className="mb-4 flex gap-2">
            <button
              onClick={() => setShowTranslation(true)}
              className={clsx(
                'px-3 py-1 text-sm rounded',
                showTranslation
                  ? 'bg-primary-600 text-white'
                  : 'bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-300 dark:hover:bg-gray-600'
              )}
            >
              译文
            </button>
            <button
              onClick={() => setShowTranslation(false)}
              className={clsx(
                'px-3 py-1 text-sm rounded',
                !showTranslation
                  ? 'bg-primary-600 text-white'
                  : 'bg-gray-200 dark:bg-gray-700 text-gray-700 dark:text-gray-300 hover:bg-gray-300 dark:hover:bg-gray-600'
              )}
            >
              原文
            </button>
          </div>
        )}

        {article.translation && hasTranslatedTitle && !hasTranslatedContent && (
          <div className="mb-4 p-3 bg-blue-50 dark:bg-blue-900/30 border border-blue-200 dark:border-blue-800 rounded text-sm text-blue-700 dark:text-blue-300">
            💡 当前仅翻译了标题，正文显示原文。点击右上角 <Languages className="w-3 h-3 inline mx-1" /> 按钮可翻译全文。
          </div>
        )}

        {showingTranslation && hasTranslatedContent ? (
          <div
            className="prose prose-sm dark:prose-invert max-w-none dark:text-gray-200"
            dangerouslySetInnerHTML={{ __html: sanitizeHtml(translatedData.content) }}
          />
        ) : (
          <div
            className="prose prose-sm dark:prose-invert max-w-none dark:text-gray-200"
            dangerouslySetInnerHTML={{ __html: sanitizeHtml(article.full_content || article.content || '') }}
          />
        )}
      </article>
    </>
  )
}
