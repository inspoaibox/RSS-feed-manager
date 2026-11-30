import { useState, useEffect } from 'react'
import { Outlet } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Menu, Rss, Bell } from 'lucide-react'
import { useSiteStore } from '@/stores/siteStore'
import api from '@/services/api'
import type { UnreadCountResponse } from '@/types/notification'
import NotificationModal from '@/components/NotificationModal'
import { Sidebar } from './Sidebar'

export default function MainLayout() {
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [notificationModalOpen, setNotificationModalOpen] = useState(false)
  const [hasShownInitialNotification, setHasShownInitialNotification] = useState(false)
  const siteName = useSiteStore((state) => state.siteName)

  const { data: unreadData } = useQuery({
    queryKey: ['unread-count'],
    queryFn: async () => {
      const response = await api.get<UnreadCountResponse>('/notifications/unread/count')
      return response.data
    },
    refetchInterval: 60000,
  })

  const unreadCount = unreadData?.count || 0

  useEffect(() => {
    if (unreadCount > 0 && !hasShownInitialNotification) {
      setNotificationModalOpen(true)
      setHasShownInitialNotification(true)
    }
  }, [unreadCount, hasShownInitialNotification])

  return (
    <div className="flex h-screen bg-gray-50 dark:bg-gray-900">
      <Sidebar
        isOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        onOpenNotifications={() => setNotificationModalOpen(true)}
        unreadCount={unreadCount}
      />

      <main className="flex-1 flex flex-col overflow-hidden">
        {/* Mobile header */}
        <header className="lg:hidden flex items-center gap-4 p-4 bg-white dark:bg-gray-800 border-b border-gray-200 dark:border-gray-700 shadow-sm">
          <button
            onClick={() => setSidebarOpen(true)}
            className="p-2 text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 rounded-lg transition-colors"
          >
            <Menu className="w-5 h-5" />
          </button>
          <div className="flex items-center gap-2 flex-1">
            <div className="w-8 h-8 bg-primary-600 rounded-lg flex items-center justify-center">
              <Rss className="w-4 h-4 text-white" />
            </div>
            <h1 className="text-lg font-semibold text-gray-900 dark:text-white">{siteName}</h1>
          </div>
          <button
            onClick={() => setNotificationModalOpen(true)}
            className="relative p-2 text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-700 rounded-lg transition-colors"
          >
            <Bell className="w-5 h-5" />
            {unreadCount > 0 && (
              <span className="absolute -top-0.5 -right-0.5 w-5 h-5 bg-red-500 text-white text-xs font-medium rounded-full flex items-center justify-center">
                {unreadCount > 9 ? '9+' : unreadCount}
              </span>
            )}
          </button>
        </header>

        <div className="flex-1 overflow-auto">
          <Outlet />
        </div>
      </main>

      <NotificationModal
        isOpen={notificationModalOpen}
        onClose={() => setNotificationModalOpen(false)}
      />
    </div>
  )
}
