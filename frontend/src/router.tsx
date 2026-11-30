import { QueryClientProvider, useQueryClient } from "@tanstack/react-query"
import { Spin } from "antd"
import { useEffect, useRef, useState } from "react"
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from "react-router-dom"

import App from "./App"
import { createQueryClient, type NotificationListResponse } from "./api/queries"
import { login, logout, refreshSession, type LoginValues, type Session, type ShopAccess } from "./auth"
import AgentPage from "./pages/agent"
import AnalyticsPage from "./pages/analytics"
import ApprovalsPage from "./pages/approvals"
import AuditPage from "./pages/audit"
import CatalogPage from "./pages/catalog"
import KnowledgePage from "./pages/knowledge"
import LoginPage from "./pages/login"
import NotificationsPage from "./pages/notifications"
import OrdersPage from "./pages/orders"
import PermissionsPage from "./pages/permissions"
import PromotionsPage from "./pages/promotions"
import SandboxPage from "./pages/sandbox"
import TasksPage from "./pages/tasks"

function WorkspaceLayout({
  shop,
  shops,
  userName,
  isOrgAdmin,
  sandboxMode,
  businessDate,
  onSelectShop,
  onLogout,
}: {
  shop: ShopAccess
  shops: ShopAccess[]
  userName: string
  isOrgAdmin: boolean
  sandboxMode: boolean
  businessDate?: string | null
  onSelectShop: (shopId: number) => void
  onLogout: () => Promise<void>
}) {
  const queryClient = useQueryClient()
  const [unreadCount, setUnreadCount] = useState(0)

  useEffect(() => {
    let active = true
    const readCachedUnread = () => {
      if (!active) return
      const allData = queryClient.getQueryData<NotificationListResponse>([
        "shop",
        shop.id,
        "notifications",
        false,
      ])
      const unreadOnlyData = queryClient.getQueryData<NotificationListResponse>([
        "shop",
        shop.id,
        "notifications",
        true,
      ])
      setUnreadCount(allData?.unread_count ?? unreadOnlyData?.unread_count ?? 0)
    }

    readCachedUnread()
    const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
      if (
        event.query.queryKey[0] === "shop" &&
        event.query.queryKey[1] === shop.id &&
        event.query.queryKey[2] === "notifications"
      ) {
        queueMicrotask(readCachedUnread)
      }
    })
    return () => {
      active = false
      unsubscribe()
    }
  }, [queryClient, shop.id])

  return (
    <App
      shopName={shop.name}
      shopTimezone={shop.timezone}
      userName={userName}
      shops={shops}
      activeShopId={shop.id}
      unreadCount={unreadCount}
      isOrgAdmin={isOrgAdmin}
      sandboxMode={sandboxMode}
      businessDate={businessDate}
      onSelectShop={onSelectShop}
      onLogout={onLogout}
    >
      <Outlet />
    </App>
  )
}

function AuthRoutes() {
  const location = useLocation()
  const [session, setSession] = useState<Session | null>()
  const [activeShopId, setActiveShopId] = useState<number | null>(null)
  const startup = useRef<Promise<Session | null> | null>(null)

  useEffect(() => {
    let active = true
    startup.current ??= refreshSession().catch(() => null)
    void startup.current.then((restored) => {
      if (active) setSession(restored)
    })
    return () => { active = false }
  }, [])

  async function handleLogin(values: LoginValues) {
    const nextSession = await login(values)
    setSession(nextSession)
    setActiveShopId(nextSession.shops[0]?.id ?? null)
  }

  async function handleLogout() {
    if (!session) return
    await logout(session.access_token)
    setSession(null)
    setActiveShopId(null)
  }

  if (session === undefined) return <Spin fullscreen tip="正在检查登录状态" />
  const shops = session?.shops ?? []
  const shop = shops.find(item => item.id === activeShopId) ?? shops[0]
  const isOrgAdmin = Boolean(session?.is_org_admin)
  const sandboxMode = session?.sandbox_mode ?? true
  const businessDate = session?.business_date ?? "2026-11-21"
  const loginRedirect = <Navigate to="/login" state={{ from: `${location.pathname}${location.search}${location.hash}` }} replace />
  const apiAuth = session ? {
    accessToken: session.access_token,
    onSessionRenewed: setSession,
    onSignIn: () => {
      setSession(null)
      setActiveShopId(null)
    },
  } : null
  const shopRead = session && shop && apiAuth ? {
    shopId: shop.id,
    ...apiAuth,
  } : null

  return (
    <Routes>
      <Route
        path="/login"
        element={shop
          ? <Navigate to={location.state?.from ?? "/"} replace />
          : <LoginPage onLogin={handleLogin} />}
      />
      <Route
        element={shop && shopRead && session
          ? (
            <WorkspaceLayout
              shop={shop}
              shops={shops}
              userName={session.user.name}
              isOrgAdmin={isOrgAdmin}
              sandboxMode={sandboxMode}
              businessDate={businessDate}
              onSelectShop={setActiveShopId}
              onLogout={handleLogout}
            />
          )
          : loginRedirect}
      >
        <Route
          path="/"
          element={shop && shopRead
            ? <AgentPage shopName={shop.name} {...shopRead} />
            : null}
        />
        <Route
          path="/catalog"
          element={shop && shopRead
            ? <CatalogPage key={shop.id} shopRoles={shop.roles} userId={session?.user.id ?? 0} {...shopRead} />
            : null}
        />
        <Route
          path="/catalog/price-changes/:requestId"
          element={shop && shopRead
            ? <CatalogPage key={shop.id} shopRoles={shop.roles} userId={session?.user.id ?? 0} {...shopRead} />
            : null}
        />
        <Route
          path="/analytics"
          element={shop && shopRead
            ? <AnalyticsPage shopName={shop.name} {...shopRead} />
            : null}
        />
        <Route
          path="/promotions"
          element={shop && shopRead
            ? <PromotionsPage shopName={shop.name} shopRoles={shop.roles} userId={session?.user.id ?? 0} {...shopRead} />
            : null}
        />
        <Route
          path="/promotions/:promotionId"
          element={shop && shopRead
            ? <PromotionsPage shopName={shop.name} shopRoles={shop.roles} userId={session?.user.id ?? 0} {...shopRead} />
            : null}
        />
        <Route
          path="/orders"
          element={shop && shopRead
            ? <OrdersPage shopName={shop.name} shopRoles={shop.roles} userId={session?.user.id ?? 0} {...shopRead} />
            : null}
        />
        <Route
          path="/orders/refunds/:refundId"
          element={shop && shopRead
            ? <OrdersPage shopName={shop.name} shopRoles={shop.roles} userId={session?.user.id ?? 0} {...shopRead} />
            : null}
        />
        <Route
          path="/orders/:orderId"
          element={shop && shopRead
            ? <OrdersPage shopName={shop.name} shopRoles={shop.roles} userId={session?.user.id ?? 0} {...shopRead} />
            : null}
        />
        <Route
          path="/approvals"
          element={shop && shopRead && session
            ? <ApprovalsPage shopRoles={shop.roles} userName={session.user.name} {...shopRead} />
            : null}
        />
        <Route
          path="/approvals/:approvalId"
          element={shop && shopRead && session
            ? <ApprovalsPage shopRoles={shop.roles} userName={session.user.name} {...shopRead} />
            : null}
        />
        <Route
          path="/tasks"
          element={shop && shopRead
            ? <TasksPage shopName={shop.name} shopRoles={shop.roles} {...shopRead} />
            : null}
        />
        <Route
          path="/tasks/:jobId"
          element={shop && shopRead
            ? <TasksPage shopName={shop.name} shopRoles={shop.roles} {...shopRead} />
            : null}
        />
        <Route
          path="/notifications"
          element={shop && shopRead
            ? <NotificationsPage shopName={shop.name} {...shopRead} />
            : null}
        />
        <Route
          path="/knowledge"
          element={shop && shopRead
            ? <KnowledgePage shopName={shop.name} shopRoles={shop.roles} {...shopRead} />
            : null}
        />
        <Route
          path="/permissions"
          element={apiAuth
            ? <PermissionsPage isOrgAdmin={isOrgAdmin} {...apiAuth} />
            : null}
        />
        <Route
          path="/audit"
          element={shop && shopRead
            ? <AuditPage shopName={shop.name} {...shopRead} />
            : null}
        />
        <Route
          path="/sandbox"
          element={apiAuth
            ? (
              <SandboxPage
                isOrgAdmin={isOrgAdmin}
                sandboxMode={sandboxMode}
                onBusinessDateChanged={nextDate =>
                  setSession(prev => (prev ? { ...prev, business_date: nextDate } : prev))
                }
                {...apiAuth}
              />
            )
            : null}
        />
      </Route>
      <Route
        path="*"
        element={shop && session
          ? <App shopName={shop.name} userName={session.user.name} shops={shops} activeShopId={shop.id} onSelectShop={setActiveShopId} onLogout={handleLogout} />
          : loginRedirect}
      />
    </Routes>
  )
}

export default function AppRouter() {
  const [queryClient] = useState(() => createQueryClient())
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  )
}
