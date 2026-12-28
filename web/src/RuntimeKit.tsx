import { useEffect, useReducer, useRef, useState, type ReactNode } from 'react'
import { AlertCircle, ChevronRight, Layers3, LogOut, Menu, RefreshCw, Store, X, type LucideIcon } from 'lucide-react'
import { api, ApiError, logout, type User } from './api'

export type List<T> = { items: T[] }
type Result<T> = { path: string; data?: T; error?: string; loading: boolean }
const roles: Record<string, string> = { admin: '管理员', visitor: '访客', operator: '运营', reviewer: '审核员', agent: '客服', service: '服务账号' }

/** 递增重读序号。参数值为当前数字，返回下一数字，无异常。 */
function advance(value: number) { return value + 1 }

/** 生成仅用于请求去重的随机编号。无参数，返回字符串，浏览器缺少随机源时抛出异常。 */
export function requestId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  return Array.from(bytes, hex).join('')
}

/** 将字节转为固定两位的十六进制。参数为数字，返回字符串，无异常。 */
function hex(value: number) { return value.toString(16).padStart(2, '0') }

/** 将接口时间转为本地可读日期。参数为时间字符串，返回字符串；非法值保持原文，无异常。 */
export function date(value: string) {
  const instant = new Date(value)
  return Number.isNaN(instant.valueOf()) ? value : instant.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
}

/** 统一呈现请求错误。参数为未知异常，返回可显示字符串，无异常。 */
export function errorText(reason: unknown) { return reason instanceof Error ? reason.message : '操作未完成，请重试。' }

/** 发送同源业务写入。参数为接口字符串和可选的请求内容，返回响应 Promise<T>，失败抛出接口异常。 */
export function post<T = void>(path: string, body?: unknown) {
  return api<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })
}

/** 读取单一资源。参数为接口字符串或表示暂停的空串，返回数据、加载状态与重读方法；网络异常转为可重试提示。 */
export function useResource<T>(path: string) {
  const [revision, refresh] = useReducer(advance, 0)
  const [state, setState] = useState<Result<T>>({ path: '', loading: false })
  /** 切换记录时取消上一个请求。无参数，返回可选清理函数，接口异常以状态展示。 */
  function load() {
    if (!path) {
      setState({ path: '', loading: false })
      return
    }
    const controller = new AbortController()
    /** 同路径重读时保留原表单，换路径时立即隔离旧内容。参数为旧资源，返回读取状态，无异常。 */
    function pending(old: Result<T>) { return { path, loading: true, data: old.path === path ? old.data : undefined } }
    /** 接收最新响应。参数为泛型数据，无返回值，无异常。 */
    function receive(data: T) { if (!controller.signal.aborted) setState({ path, data, loading: false }) }
    /** 保留可供核对的旧记录并提示重新获取。参数为未知异常，无返回值，无异常。 */
    function failed(reason: unknown) {
      /** 标记当前资源的错误。参数为旧资源对象，返回新状态，无异常。 */
      function mark(old: Result<T>) {
        // 权限撤销或记录已删除时立即移除旧正文，断网仅保留同一路径的可核对内容。
        const revoked = reason instanceof ApiError && [401,403,404].includes(reason.status)
        return {path, data:revoked ? undefined : old.data, loading:false, error:errorText(reason)}
      }
      if (!controller.signal.aborted) setState(mark)
    }
    setState(pending)
    void api<T>(path, { signal: controller.signal }).then(receive, failed)
    /** 终止失效读取。无参数、返回值和异常。 */
    return function cancel() { controller.abort() }
  }
  useEffect(load, [path, revision])
  const current = state.path === path ? state : { path, loading: !!path }
  return { ...current, refresh }
}

/** 呈现首次加载与可恢复错误。参数为读取状态及重试函数，返回元素或空值，无异常。 */
export function Reading({ state }: { state: Result<unknown> & { refresh: () => void } }) {
  if (state.error) return <div className="notice danger between" role="alert"><span><AlertCircle size={16}/> {state.error}</span><button className="small" onClick={state.refresh}><RefreshCw/>重新读取</button></div>
  return state.loading && !state.data ? <div className="loading" role="status">正在读取…</div> : null
}

/** 串行执行提交。无参数，返回操作状态、提示和异步执行方法；业务异常保留为可见文本。 */
export function useAction() {
  const lock = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  /** 执行一次操作。参数为异步无参函数及可选成功说明，返回 Promise<void>，捕获并展示异常。 */
  async function run(task: () => Promise<void>, message = '') {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    setSuccess('')
    try {
      await task()
      setSuccess(message)
    } catch (reason) {
      setError(errorText(reason))
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  /** 清除操作提示。无参数、返回值和异常。 */
  function clear() { setError(''); setSuccess('') }
  const notice = error ? <div className="notice danger" role="alert">{error}</div> : success ? <div className="notice success" role="status">{success}</div> : null
  return { busy, run, notice, clear, error }
}

export type MenuItem = { title: string; icon: LucideIcon; group?: string }
type LayoutProps = {
  user: User; name: string; slug: string; icon: LucideIcon; mode?: string; page: string
  menu: MenuItem[]; navigate: (title: string) => void; children: ReactNode
}

/** 提供店铺身份与响应式导航。参数为产品元数据、身份、可用菜单、切页函数和内容，返回工作区元素，无异常。 */
export function Workspace({ user, name, slug, icon: Icon, mode, page, menu, navigate, children }: LayoutProps) {
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const nav = useRef<HTMLElement>(null)
  /** 收起移动端导航。无参数、返回值和异常。 */
  function close() { setOpen(false) }
  /** 展开移动端导航。无参数、返回值和异常。 */
  function show() { setOpen(true) }
  /** 监听退出键与屏幕变化。无参数，返回可选的回收函数，无异常。 */
  function manageFocus() {
    if (!open) return
    const mq = matchMedia('(max-width: 900px)')
    nav.current?.querySelector<HTMLButtonElement>('[aria-current]')?.focus()
    /** 响应退出键。参数为键盘事件，无返回值和异常。 */
    function escape(event: KeyboardEvent) { if (event.key === 'Escape') close() }
    document.addEventListener('keydown', escape)
    mq.addEventListener('change', close)
    /** 释放监听并在工作区解除禁用后归还焦点。无参数、返回值和异常。 */
    return function release() {
      document.removeEventListener('keydown', escape)
      mq.removeEventListener('change', close)
      trigger.current?.focus()
    }
  }
  useEffect(manageFocus, [open])
  /** 渲染单个可用菜单。参数为菜单对象，返回导航元素，无异常。 */
  function entry({ title, icon: Symbol, group }: MenuItem) {
    /** 导航并收起菜单。无参数、返回值和异常。 */
    function select() { navigate(title); close(); window.scrollTo(0, 0) }
    return <div key={title}>{group && <div className="nav-label">{group}</div>}
      <button className={'nav-item' + (page === title ? ' active' : '')} aria-current={page === title ? 'page' : undefined} onClick={select}><Symbol/>{title}</button></div>
  }
  return <div className={open ? 'app nav-open' : 'app'} data-product={slug}>
    <aside className="sidebar" id="nav" ref={nav}>
      <div className="brand"><span className="brand-mark"><Layers3/></span>Atlas
        {open && <button className="icon-btn" style={{marginLeft:'auto'}} aria-label="关闭菜单" onClick={close}><X/></button>}</div>
      <div className="product"><Icon/><strong>{name}</strong></div>
      <nav className="nav" aria-label="工作空间">{menu.map(entry)}</nav>
      <div className="sidebar-footer"><span className="avatar">{user.name.slice(0,1)}</span>
        <div>{user.name}<small>{roles[user.role] ?? user.role}</small></div>
        <button className="icon-btn" style={{marginLeft:'auto'}} title="退出登录" aria-label="退出登录" onClick={logout}><LogOut/></button></div>
    </aside>
    {open && <button className="backdrop" aria-label="收起导航" onClick={close}/>}
    <div className="workspace" inert={open}>
      <header className="topbar">
        <button className="icon-btn menu-toggle" ref={trigger} aria-label="菜单" aria-controls="nav" aria-expanded={open} onClick={show}><Menu/></button>
        <div className="breadcrumb"><span>{name}</span><ChevronRight/><strong>{page}</strong></div>
        <div className="top-actions">{mode && <span className="badge info">{mode}</span>}<span className="row"><Store size={16}/>{user.shop_id === 'shop-a' ? 'A 店' : user.shop_id === 'shop-b' ? 'B 店' : user.shop_id}</span></div>
      </header>
      <main className="content">{children}</main>
    </div>
  </div>
}
