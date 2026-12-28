import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import { Activity, ArrowRight, BookOpenCheck, Boxes, Braces, ChevronRight, CircleStop, Clock3, Cpu, FileQuestion, GitBranch, History, ListFilter, Play, RefreshCw, RotateCcw, Search, Settings2, Workflow, Zap } from 'lucide-react'
import { api, type User } from './api'
import { Workspace, Reading, date, post, requestId, useAction, useResource, type List, type MenuItem } from './RuntimeKit'
import { Expertise } from './Expertise'
import { Playbook, learningName } from './Playbook'
import { Catalog } from './Catalog'
import './atlas.css'
import './product.css'

type Tool = { name: string; description: string; parallel: boolean; parameters: unknown; dependency?: string; timeout_ms: number }
type Runtime = {
  learning_provider?:string; learning_model?:string; demo_enabled?:boolean; demo_product_id?:string
  ready: boolean; missing: string[]; provider: string; model: string; knowledge: string; assets: string; safety: string; tools: Tool[]
  limits: { max_steps: number; max_calls: number; max_retries: number; max_tokens: number; model_timeout_ms: number; timeout_ms: number; tool_timeout_ms: number }
}
type Step = { offset_ms: number; source_ids: string[]; step: number; call_id: string; tool: string; arguments: unknown; status: string; code: string; summary: string; elapsed_ms: number; parallel: boolean }
type Source = { url?: string; call_id?: string; id: string; kind: string; text: string; version: number; product_id: string }
type Run = {
  playbook_version?:number|null; experience_mode?:string; experience_version?:number|null; can_control?:boolean; can_forget?:boolean
  usage?: { step: number; provider_tokens: number | null }[]
  id: string; trace_id: string; session_id: string; product_id: string; provider: string; model: string; status: string
  message: string; answer: string; reason: string; reason_text: string; purged: boolean; retries: number; tokens: number; steps: Step[]; sources: Source[]; ticket_id?: string
  elapsed_ms: number; model_steps: number; tool_calls: number; max_steps: number; created_at: string; quote_requested: boolean
}
const modes: Record<string, string> = { offline: '离线模式', cli:'本机模型', appkey:'外部模型', ark: '火山方舟', gateway: '模型网关' }
const statuses: Record<string, string> = { queued: '排队中', running: '执行中', completed: '已完成', handoff: '转人工', cancelled: '已取消', interrupted: '已中断' }
const stepLabels: Record<string, string> = { ok: '成功', error: '异常', timeout: '超时', denied: '拒绝', cancelled: '已取消' }
const sourceLabels: Record<string, string> = { knowledge: '知识', image: '图片', video: '视频', experience: '专家示范', quote: '报价引用' }
const matches:Record<string,string> = {none:'未采用示范',lexical:'词法匹配',semantic:'模型语义判定'}
const suggestions = [
  { label: '多工具协作', text: '指南有几份，能看图片和讲解视频吗，今天多少钱？' },
  { label: '缺少资料', text: '能代办签证吗？' },
  { label: '一步预算', text: '服务包里有几份指南？' }
]

/** 判断是否仍需轮询。参数为可选状态字符串，返回布尔值，无异常。 */
function live(status?: string) { return status === 'running' || status === 'queued' }

/** 汇总服务实际回报的计数。参数 run 为运行快照，返回可展示的用量文字或空值，历史记录缺计量时不抛异常。 */
function reportedUsage(run: Run): string | null {
  if (run.provider === 'offline' || !run.model_steps) return null
  if (!run.usage?.some(item => item.provider_tokens != null)) return '用量未回报'
  const measured = new Set<number>()
  let total = 0
  // 旧快照可能没有逐步计量，失败或超时也可能只有预算预留。缺一步就不能标为本次总用量。
  for (const item of run.usage) {
    const count = item.provider_tokens
    if (!Number.isSafeInteger(item.step) || item.step < 1 || item.step > run.model_steps ||
        measured.has(item.step) || count === null || !Number.isSafeInteger(count) || count <= 0) {
      return '用量回报不完整'
    }
    measured.add(item.step)
    total += count
  }
  if (measured.size !== run.model_steps || !Number.isSafeInteger(total)) return '用量回报不完整'
  // 网关可独立进行评测演练，页面只展示本次通道的回报，不把它解释为供应商账单。
  return (run.provider === 'gateway' ? '网关回报 ' : '模型回报 ') + total + ' Token'
}

/** 呈现运行或工具状态。参数为状态字符串对象，返回状态标签，无异常。 */
function Status({ value }: { value: string }) {
  const tone = ['ok', 'completed'].includes(value) ? 'success' : live(value) ? 'info' : ['handoff', 'timeout'].includes(value) ? 'warning' : value === 'cancelled' ? 'neutral' : 'danger'
  return <span className={'badge ' + tone}>{statuses[value] ?? stepLabels[value] ?? value}</span>
}

/** 展示运行瀑布、单次观察和引用。参数为当前运行对象，返回双栏详情元素，无异常。 */
function Trace({ run }: { run: Run }) {
  const [index, select] = useState(0)
  const [sources, showSources] = useState(false)
  const current = run.steps[index] ?? run.steps[0]
  // 服务端保存了真实起始偏移，时间轴中的空白保留给安全检查和模型调用。
  const total = Math.max(1,run.elapsed_ms)
  const [mediaError,setMediaError] = useState('')
  /** 标记加载失败的素材。参数为媒体事件，无返回值和异常。 */
  function mediaFailed(event: React.SyntheticEvent<HTMLMediaElement | HTMLImageElement>) { setMediaError(event.currentTarget.getAttribute('src') ?? '') }
  /** 渲染可选择的耗时行。参数为调用项和数组序号，返回按钮，无异常。 */
  function span(item: Step, position: number) {
    /** 聚焦对应的观察记录。无参数、返回值和异常。 */
    function inspect() { select(position); showSources(false) }
    return <button key={position} className="span-row" aria-pressed={current === item && !sources} onClick={inspect}>
      <span><small>{String(item.step).padStart(2,'0')}</small> {item.tool}</span>
      <span className="track">{item.elapsed_ms === 0 ? <b className="zero-mark" style={{ marginLeft: Math.min(99.5,100 * item.offset_ms / total) + '%' }}/> : <i className={item.status} style={{marginLeft: 100 * item.offset_ms / total + '%',width: 100 * item.elapsed_ms / total + '%'}}/>}</span>
      <span className="mono">{item.elapsed_ms} ms</span><Status value={item.status}/>
    </button>
  }
  /** 展示单条引用。参数为来源记录和序号，返回引用元素，无异常。 */
  function cite(item: Source, position: number) {
    const prefix = '/api/runs/' + encodeURIComponent(run.id) + '/media/' + encodeURIComponent(item.id)
    const valid = item.url && (item.url === prefix || item.url.startsWith(prefix + '#t='))
    return <div className="inset" key={position}><div className="between"><strong>{sourceLabels[item.kind] ?? item.kind}</strong>
      {item.version != null && <small>v{item.version}</small>}</div><p>{item.text}</p><small className="mono">{item.id}</small>
      {item.call_id && <small>调用 · {item.call_id}</small>}
      {valid && (item.url === mediaError ? <p className="error">媒体暂不可用，请核对素材状态。</p> :
        item.kind === 'image' ? <img src={item.url} alt={item.text} onError={mediaFailed}/> :
        item.kind === 'video' && <video controls playsInline preload="metadata" src={item.url} onError={mediaFailed} aria-label={item.text}/>)}</div>
  }
  /** 打开观察。无参数、返回值和异常。 */
  function observation() { showSources(false) }
  /** 打开引用。无参数、返回值和异常。 */
  function citations() { showSources(true) }
  return <div className="trace-layout">
    <section className="panel stack">
      <div className="panel-head"><h2><Activity/> 执行瀑布</h2><span className="muted">{run.tool_calls} 次调用</span></div>
      {run.steps.length ? <>
        <div className="waterfall">{run.steps.map(span)}</div>
        <small>时间轴 0 至 {run.elapsed_ms} ms，按服务端记录的开始偏移和调用耗时绘制。</small>
      </> : <p className="inset">{live(run.status) ? '正在等待工具观察…' : '本次运行没有工具记录。'}</p>}
      <details><summary>请求标识与模型</summary><dl className="kv">
        <dt>追踪编号</dt><dd className="mono">{run.trace_id}</dd><dt>运行编号</dt><dd className="mono">{run.id}</dd>
        <dt>会话</dt><dd className="mono">{run.session_id}</dd><dt>商品</dt><dd>{run.product_id}</dd>
        <dt>专家总纲</dt><dd>{run.playbook_version ? 'v'+run.playbook_version : run.playbook_version===null?'未使用':'未记录'}</dd>
        <dt>示范经验</dt><dd>{run.experience_mode ? matches[run.experience_mode] ?? run.experience_mode : '未记录'}
          {run.experience_version!=null && ' · v'+run.experience_version}</dd>
        <dt>服务</dt><dd>{modes[run.provider] ?? run.provider} · {run.model}</dd><dt>发起时间</dt><dd>{date(run.created_at)}</dd>
      </dl></details>
    </section>
    <section className="panel stack">
      <div className="tabs"><button className={!sources ? 'active' : ''} aria-pressed={!sources} onClick={observation}>观察详情</button>
        <button className={sources ? 'active' : ''} aria-pressed={sources} onClick={citations}>来源引用 · {run.sources.length}</button></div>
      {sources ? run.sources.length ? run.sources.map(cite) : <p className="muted">暂无来源引用。</p> : !current ?
        <p className="muted">尚无工具观察。</p> : <>
          <div className="between"><h3 className="mono">{current.tool}</h3><Status value={current.status}/></div>
          <p>{current.summary}</p><dl className="kv"><dt>调用标识</dt><dd className="mono">{current.call_id}</dd>
            <dt>开始偏移</dt><dd>+{current.offset_ms} ms</dd><dt>执行方式</dt><dd>{current.parallel ? '并行' : '串行'} · {current.elapsed_ms} ms</dd>
            {current.code && <><dt>结果码</dt><dd>{current.code}</dd></>}</dl>
          {!!current.source_ids?.length && <button className="link" onClick={citations}>检查 {current.source_ids.length} 条工具引用<ChevronRight/></button>}
          <div><h4>工具参数</h4><pre>{JSON.stringify(current.arguments, null, 2)}</pre></div>
        </>}
    </section>
  </div>
}

type Draft = { product: string; question: string }
type DebugProps = { runtime?: Runtime; user: User; runId: string; openRun: (id: string) => void; openTicket?: (id: string) => void; history: Run[]; draft?: Draft }

/** 调试单次运行。参数为运行时配置、记录、历史及跳转方法，返回调试台元素，接口异常交由状态栏提示。 */
function Debug({ runtime, user, runId, openRun, openTicket, history, draft }: DebugProps) {
  const selected = useResource<Run>(runId ? '/api/runs/' + encodeURIComponent(runId) : '')
  const run = selected.data
  const usage = run && reportedUsage(run)
  const action = useAction()
  const [message, setMessage] = useState(draft?.question ?? '')
  const [limit, setLimit] = useState('')
  const [session, setSession] = useState('')
  const [product, setProduct] = useState(draft?.product ?? '')
  const request = useRef({ fingerprint: '', id: '' })
  const running = live(run?.status)
  const busy = action.busy || running
  // 权限和演练商品取自当前店铺的服务端授权，接口缺少字段时不推测归属或默认商品。
  const controlAllowed = run?.can_control===true
  const sampleProduct = runtime?.provider==='offline' && runtime.ready && runtime.demo_enabled===true
    ? runtime.demo_product_id ?? '' : ''
  const catalog = useResource<List<{product_id:string;enabled:boolean}>>(user.role==='admin' && runtime?.knowledge==='local' ?
    '/api/local/products?limit=100' : '')
  const enabled = catalog.data?.items.filter(/** 仅允许带入启用的目录项。参数为商品记录，返回布尔值，无异常。 */
    item=>item.enabled) ?? []
  const runnable = !!runtime?.ready && !!message.trim() && !!product.trim() && !busy && !selected.loading
  const refresh = selected.refresh
  /** 仅当任务活跃且上一请求已结束时安排下次读取。无参数，返回可选清理函数，无异常。 */
  function poll() {
    if (!running || selected.loading || selected.error) return
    const timer = window.setTimeout(refresh, 950)
    /** 页面切换时停止轮询。无参数、返回值和异常。 */
    return function cancel() { window.clearTimeout(timer) }
  }
  useEffect(poll, [running, selected.loading, selected.error, refresh, runId])
  /** 更新问题。参数为文本域事件，无返回值和异常。 */
  function edit(event: ChangeEvent<HTMLTextAreaElement>) { setMessage(event.target.value) }
  /** 更新步数限制。参数为输入事件，无返回值和异常。 */
  function budget(event: ChangeEvent<HTMLInputElement>) { setLimit(event.target.value) }
  /** 更新会话。参数为输入事件，无返回值和异常。 */
  function changeSession(event: ChangeEvent<HTMLInputElement>) { setSession(event.target.value) }
  /** 更新商品。参数为输入事件，无返回值和异常。 */
  function changeProduct(event: ChangeEvent<HTMLInputElement>) { setProduct(event.target.value) }
  /** 选择一条可编辑示例。参数为示例与下标，返回按钮元素，无异常。 */
  function sample(item: (typeof suggestions)[number], index: number) {
    /** 填入问题并调整预算。无参数、返回值和异常。 */
    function choose() { setMessage(item.text); setProduct(sampleProduct); setSession(''); setLimit(index === 2 ? '1' : '') }
    return <button key={item.label} className="small" type="button" onClick={choose}>{item.label}</button>
  }
  /** 发起后台运行，重试同一输入沿用请求与会话。无参数，返回 Promise<void>，失败向操作栏抛出接口异常。 */
  async function start() {
    const input = { message: message.trim(), product_id: product.trim(), max_steps: limit ? Number(limit) : undefined, background: user.role!=='service' }
    const fingerprint = JSON.stringify([input, session.trim()])
    if (fingerprint !== request.current.fingerprint) request.current = { fingerprint, id: requestId() }
    const id = request.current.id
    const created = await post<Run>('/api/runs', { ...input, session_id: session.trim() || 'web-' + id, request_id: id })
    request.current.fingerprint = ''
    openRun(created.id)
    refresh()
  }
  /** 提交表单。参数为表单事件，无返回值，错误转为页面提示。 */
  function submit(event: FormEvent) { event.preventDefault(); if (runnable) void action.run(start) }
  /** 对已选任务执行合法的取消或恢复。无参数，返回 Promise<void>，接口异常向上传递。 */
  async function control(resume: boolean) {
    try { await post('/api/runs/' + encodeURIComponent(runId) + (resume ? '/resume' : '/cancel')) }
    finally { refresh() }
  }
  /** 排他执行任务控制。无参数、返回值和异常。 */
  function manage() { void action.run(cancelRun) }
  /** 提交取消。无参数，返回 Promise<void>，冲突传给操作提示。 */
  function cancelRun() { return control(false) }
  /** 提交恢复。无参数，返回 Promise<void>，冲突传给操作提示。 */
  function restartRun() { return control(true) }
  /** 进入恢复流程。无参数、返回值和异常。 */
  function resume() { void action.run(restartRun) }
  /** 打开对应工单。无参数、返回值和异常。 */
  function ticket() { if (run?.ticket_id) openTicket?.(run.ticket_id) }
  /** 恢复运行输入用于同会话追问。无参数、返回值和异常。 */
  function reuse() {
    if (!run) return
    setMessage(run.message); setSession(run.session_id); setProduct(run.product_id); setLimit(String(run.max_steps))
    document.getElementById('debug-message')?.focus()
  }
  /** 呈现可调试商品。参数为商品对象，返回列表选项，无异常。 */
  function productOption(row:{product_id:string}) {return <option key={row.product_id} value={row.product_id}/>}
  /** 渲染最近记录。参数为单次运行，返回跳转按钮，无异常。 */
  function recent(item: Run) {
    /** 进入本次运行。无参数、返回值和异常。 */
    function view() { openRun(item.id) }
    return <button className="list-item" key={item.id} onClick={view}><Status value={item.status}/><span className="truncate">{item.purged ? '已清除正文' : item.message}</span><small>{date(item.created_at)}</small><ChevronRight/></button>
  }
  return <>
    <div className="page-head"><div><h1>运行调试</h1><p>输入商品问题，检查工具选择、调用结果和引用依据。</p></div>
      {runtime && <span className="tag"><Cpu size={15}/>{runtime.model}</span>}</div>
    <form onSubmit={submit} className="panel stack run-launch">
      <div className="between"><label htmlFor="debug-message"><strong>咨询问题</strong></label>{sampleProduct && <div className="actions"><small>离线演练</small>{suggestions.map(sample)}</div>}</div>
      <textarea id="debug-message" placeholder="输入要核对的商品问题…" rows={2} required maxLength={2000} value={message} onChange={edit}/>
      <div className="between"><div className="row">
        <label>商品编码<input required list="debug-products" value={product} onChange={changeProduct} pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]{0,63}" maxLength={64}/></label>
        <datalist id="debug-products">{enabled.map(productOption)}</datalist>
        <label>最多步数<input type="number" min={1} max={runtime?.limits.max_steps} placeholder={String(runtime?.limits.max_steps ?? '默认')} value={limit} onChange={budget}/></label>
        <label>会话编号<input value={session} onChange={changeSession} placeholder="留空新建" maxLength={128}/></label>
      </div><button disabled={!runnable} className="primary" aria-busy={busy}><Play/>{busy ? '运行中…' : '开始运行'}</button></div>
      <Reading state={catalog}/>
      {catalog.data && !catalog.error && !enabled.length && <p className="notice info">本店暂无可用商品。请在「商品与知识」登记或启用商品，并发布知识。</p>}
      {action.notice}
    </form>
    <Reading state={selected}/>
    {run ? <>
      <section className="panel stack result">
        <div className="between"><div className="row"><Status value={run.status}/><strong>{run.purged ? '会话正文已清除' : run.message}</strong></div>
          <div className="actions">
            {!run.purged && <button className="small" disabled={action.busy} onClick={reuse}><RotateCcw/>复用输入</button>}
            {controlAllowed && !selected.error && (running || run.status === 'interrupted') && <button className="small danger" disabled={action.busy} onClick={manage}><CircleStop/>取消运行</button>}
            {controlAllowed && !selected.error && run.status === 'interrupted' && <button className="small" disabled={action.busy} onClick={resume}><Play/>恢复运行</button>}
          </div></div>
        <div aria-live="polite">{run.answer && <p className="prose">{run.answer}</p>}
          {run.reason && <p className="muted">结束原因 · {run.reason_text || run.reason}</p>}</div>
        <div className="between"><div className="row run-meta"><span><Clock3/>{run.elapsed_ms} ms</span><span><GitBranch/>{run.provider === 'offline' ? '规则决策' : '模型决策'} {run.model_steps} / {run.max_steps} 步</span>
          <span><Zap/>工具 {run.tool_calls} 次</span><span>重试 {run.retries} 次</span><span>预算占用 {run.tokens} 单位</span>
          {usage && <span>{usage}</span>}{run.quote_requested && <span className="badge info">已请求独立报价</span>}</div>
          {run.ticket_id && openTicket && <button className="link" onClick={ticket}>处理工单<ArrowRight/></button>}</div>
        {run.can_forget===true && !selected.error && !run.purged && !running && run.status !== 'interrupted' && <Removal key={run.id} session={run.session_id} refresh={refresh}/>}
      </section>
      <Trace key={run.id} run={run}/>
    </> : !runId && <section className="panel stack"><div className="panel-head"><h2><History/> 最近运行</h2></div>
      {history.length ? <div className="list recent">{history.slice(0, 5).map(recent)}</div> :
        <div className="run-guide"><Workflow/><div><h3>从一次咨询开始</h3><p className="muted">填写商品编码和咨询问题后开始运行，逐个查看调用参数与耗时。</p></div></div>}</section>}
  </>
}

/** 展示运行历史及精确筛选。参数为运行数组、打开方法与重读方法，返回查询页，无异常。 */
function Records({ openRun, admin }: { openRun: (id: string) => void; admin: boolean }) {
  const [offset,setOffset] = useState(0)
  const [trace,setTrace] = useState('')
  const list = useResource<List<Run>>('/api/runs?limit=31&offset=' + offset + (trace ? '&trace_id=' + encodeURIComponent(trace) : ''))
  const refresh = list.refresh
  const items = list.data?.items.slice(0,30) ?? []
  /** 获取上一页。无参数、返回值和异常。 */
  function prev() { setOffset(Math.max(0,offset-30)) }
  /** 获取下一页。无参数、返回值和异常。 */
  function next() { setOffset(offset+30) }
  /** 按追踪号在所有页精确查找。无参数、返回值和异常。 */
  function lookup() { setTrace(query.trim()); setQuery(''); setStatus(''); setOffset(0) }
  /** 清除全量追踪号条件。无参数、返回值和异常。 */
  function reset() { setTrace(''); setQuery(''); setOffset(0) }
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  /** 按状态和多个可见标识匹配。参数为运行记录，返回布尔值，无异常。 */
  function match(item: Run) { return (!status || item.status === status) && [item.message,item.id,item.trace_id,item.session_id,item.product_id,item.model].join(' ').toLowerCase().includes(query.trim().toLowerCase()) }
  /** 更改检索词。参数为输入事件，无返回值和异常。 */
  function search(event: ChangeEvent<HTMLInputElement>) { setQuery(event.target.value) }
  /** 更改状态。参数为选择事件，无返回值和异常。 */
  function filter(event: ChangeEvent<HTMLSelectElement>) { setStatus(event.target.value) }
  /** 渲染状态选项。参数为键值元组，返回选项元素，无异常。 */
  function option([key, label]: [string,string]) { return <option value={key} key={key}>{label}</option> }
  /** 渲染记录行。参数为运行记录，返回表格行，无异常。 */
  function row(item: Run) {
    /** 查看所选运行。无参数、返回值和异常。 */
    function open() { openRun(item.id) }
    return <tr key={item.id}><td className="wrap"><button className="link" onClick={open}>{item.message || item.id}</button><small className="mono">{item.trace_id}</small></td>
      <td><Status value={item.status}/></td><td>{item.model_steps} / {item.tool_calls}</td><td>{item.elapsed_ms} ms</td><td>{date(item.created_at)}</td></tr>
  }
  const filtered = items.filter(match)
  return <><div className="page-head"><div><h1>运行记录</h1><p>在本页的 {items.length} 条运行中检索，选择问题可打开完整追踪。</p></div><button onClick={refresh}><RefreshCw/>刷新</button></div>
    <section className="panel stack"><div className="toolbar"><label className="search"><Search/><input aria-label="搜索运行" placeholder="问题、追踪编号、会话或模型" value={query} onChange={search}/></label>
      <ListFilter size={16}/><select value={status} onChange={filter} aria-label="运行状态"><option value="">全部状态</option>{Object.entries(statuses).map(option)}</select></div>
      <div className="actions"><button className="small" onClick={lookup} disabled={!query.trim() || query.trim().length>64}>按追踪号跨页查找</button>
        {trace && <button className="small" onClick={reset}>清除追踪号 · {trace}</button>}</div>
      <Reading state={list}/>
      {filtered.length ? <div className="table-wrap"><table><thead><tr><th>问题 / 追踪编号</th><th>状态</th><th>步数 / 调用</th><th>耗时</th><th>发起时间</th></tr></thead><tbody>{filtered.map(row)}</tbody></table></div> :
        <div className="empty">没有符合条件的运行。</div>}
      <div className="pagination"><button disabled={!offset || list.loading} onClick={prev}>上一页</button>第 {offset/30+1} 页<button disabled={(list.data?.items.length ?? 0)<=30 || list.loading} onClick={next}>下一页</button></div>
      </section>{admin && <Removal refresh={refresh}/>}</>
}

/** 展示注册表、服务来源与预算。参数为运行时配置和重读函数，返回配置详情，无异常。 */
function Registry({ runtime, refresh }: { runtime: Runtime; refresh: () => void }) {
  const { limits } = runtime
  const readiness = useResource<{ready:boolean}>('/api/runtime/ready')
  /** 分别更新适配器配置及独立就绪检查。无参数、返回值和异常。 */
  function check() { refresh(); readiness.refresh() }
  /** 显示工具声明。参数为工具对象，返回可展开面板，无异常。 */
  function card(tool: Tool) {
    return <details className="panel" key={tool.name}><summary><Braces size={17}/> <strong className="mono">{tool.name}</strong> <span className="badge info">{tool.parallel ? '可并行' : '串行'}</span></summary>
      <p>{tool.description}</p><small>超时 {tool.timeout_ms} ms · {tool.dependency ? '依赖 ' + tool.dependency : '无前置工具'}</small><pre>{JSON.stringify(tool.parameters, null, 2)}</pre></details>
  }
  /** 翻译服务来源。参数为模式字符串，返回本地化字符串，无异常。 */
  function service(value: string) { return value === 'local' ? '本地' : value === 'peer' ? '跨服务' : value }
  return <><div className="page-head"><div><h1>工具注册表</h1><p>展开工具查看参数约束，运行预算由服务端统一限制。</p></div><button onClick={check}><RefreshCw/>刷新配置</button></div>
    <div className="trace-layout"><div className="stack"><h2><Boxes/> 已注册工具 · {runtime.tools.length}</h2>{runtime.tools.map(card)}</div>
      <section className="panel stack"><h2><Settings2/> 运行配置</h2><Reading state={readiness}/>
        {readiness.data?.ready && !readiness.error && <p className="notice success">当前店铺的适配器配置完整。</p>}<dl className="kv">
        <dt>经验归纳</dt><dd>{learningName(runtime.learning_provider)}{runtime.learning_model && ' · '+runtime.learning_model}</dd>
        <dt>决策引擎</dt><dd>{runtime.model}</dd><dt>知识 / 素材 / 安全</dt><dd>{[runtime.knowledge,runtime.assets,runtime.safety].map(service).join(' / ')}</dd>
        <dt>步数上限</dt><dd>{limits.max_steps}</dd><dt>调用上限</dt><dd>{limits.max_calls}</dd><dt>重试上限</dt><dd>{limits.max_retries}</dd>
        <dt>预算上限</dt><dd>{limits.max_tokens} 单位</dd><dt>决策时限</dt><dd>{limits.model_timeout_ms} ms</dd><dt>总时限</dt><dd>{limits.timeout_ms} ms</dd><dt>单工具时限</dt><dd>{limits.tool_timeout_ms} ms</dd></dl></section></div></>
}

/** 工具运行时入口。参数为已登录用户对象，返回含权限菜单的应用元素，接口异常由各工作区呈现。 */
export default function Product({ user }: { user: User }) {
  const [page, setPage] = useState('运行调试')
  const [runId, setRun] = useState('')
  const [ticketId, setTicket] = useState('')
  const [draft, setDraft] = useState<Draft>()
  const [bookProduct, setBookProduct] = useState('')
  const runtime = useResource<Runtime>('/api/runtime')
  const records = useResource<List<Run>>(page === '运行调试' && !runId ? '/api/runs?limit=30' : '')
  const expert = ['operator','agent','reviewer','admin'].includes(user.role)
  const menu: MenuItem[] = [{ title:'运行调试', icon:Workflow, group:'运行工作台' }, { title:'运行记录', icon:History }, { title:'工具注册表', icon:Boxes }]
  if (expert) menu.push({ title:'转人工工单', icon:FileQuestion, group:'专家协作' }, { title:'专家示范', icon:BookOpenCheck }, { title:'专家总纲', icon:GitBranch })
  const localAdmin = user.role === 'admin' && !runtime.error && runtime.data?.knowledge === 'local'
  if (localAdmin) menu.push({title:'商品与知识', icon:Boxes, group:'本店资料'})
  /** 切换主菜单，清除旧的定向定位。参数为页面名称字符串，无返回值和异常。 */
  function navigate(title: string) { setPage(title); setTicket(''); setDraft(undefined) }
  /** 进入示范对应的商品总纲。参数为商品编码字符串，无返回值或异常。 */
  function openBook(code:string) {setBookProduct(code); navigate('专家总纲')}
  /** 将已发布资料的商品编码和问题（字符串）送入调试表单，不自动提交，无返回值或异常。 */
  function debug(product:string, question:string) { setRun(''); setDraft({product,question}); setPage('运行调试') }
  /** 打开已有记录。参数为运行编号字符串，无返回值和异常。 */
  function openRun(id: string) { setRun(id); setPage('运行调试') }
  /** 定位转人工记录。参数为工单编号字符串，无返回值和异常。 */
  function openTicket(id: string) { setTicket(id); setPage('转人工工单') }
  return <Workspace user={user} name="工具运行时" icon={Workflow} slug="harness" menu={menu} page={page} navigate={navigate}
    mode={runtime.data && (modes[runtime.data.provider] ?? runtime.data.provider)}>
    <Reading state={runtime}/><Reading state={records}/>
    {runtime.data?.ready === false && page === '运行调试' && <div className="notice warning between">
      <span>本店配置缺失 · {runtime.data.missing.join('、')}</span><button className="small" onClick={runtime.refresh}>重新检查</button></div>}
    {page === '运行调试' && <Debug user={user} draft={draft} runtime={runtime.error || runtime.loading ? undefined : runtime.data} runId={runId} openRun={openRun} openTicket={expert ? openTicket : undefined} history={records.data?.items ?? []}/>}
    {!localAdmin && page==='商品与知识' && !runtime.loading && !runtime.error && <p className="notice warning">本店知识已切换为对端管理。</p>}
    {localAdmin && page === '商品与知识' && <Catalog debug={debug}/>}
    {page === '运行记录' && <Records openRun={openRun} admin={user.role === 'admin'}/>}
    {page === '工具注册表' && runtime.data && <Registry runtime={runtime.data} refresh={runtime.refresh}/>}
    {expert && page==='专家总纲' && <Playbook initial={bookProduct} review={['reviewer','admin'].includes(user.role)}
      provider={runtime.error || runtime.loading || !runtime.data?.ready ? undefined : runtime.data.learning_provider} model={runtime.data?.learning_model} debug={debug}/>}
    {expert && ['转人工工单','专家示范'].includes(page) && <Expertise openBook={openBook} page={page} setPage={navigate} ticketId={ticketId} openRun={openRun} review={['reviewer','admin'].includes(user.role)}/>}
  </Workspace>
}

/** 清除本人会话或管理员到期记录。参数为可选会话字符串及重读方法，返回带明确确认的操作区，错误就地展示。 */
function Removal({ session, refresh }: { session?: string; refresh: () => void }) {
  const action = useAction()
  const [days,setDays] = useState('30')
  const [confirming,setConfirming] = useState(false)
  const [count,setCount] = useState<number>()
  /** 更改保留天数并重置确认。参数为输入事件，无返回值和异常。 */
  function change(event: ChangeEvent<HTMLInputElement>) { setDays(event.target.value); setConfirming(false) }
  /** 要求再次确认目标范围。无参数、返回值和异常。 */
  function confirm() { setConfirming(true); setCount(undefined); action.clear() }
  /** 撤回本次清除。无参数、返回值和异常。 */
  function keep() { setConfirming(false); action.clear() }
  /** 依当前操作类型清除已结束记录。无参数，返回 Promise<void>，失败抛出接口异常。 */
  async function clear() {
    const result = session ? await api<{count:number}>('/api/sessions/' + encodeURIComponent(session), { method:'DELETE' }) :
      await post<{count:number}>('/api/retention?days=' + encodeURIComponent(days))
    setCount(result.count); setConfirming(false); refresh()
  }
  /** 串行执行清理。无参数、返回值和异常。 */
  function execute() { void action.run(clear) }
  return <details className={session ? '' : 'panel'}><summary>{session ? '本人会话管理' : '本店到期数据管理'}</summary>
    <div className="stack">{session ? <small>当前会话 · {session}</small> :
      <label className="field">保留天数<input type="number" value={days} onChange={change} min={1} max={3650} disabled={action.busy}/></label>}
      {action.notice}{count != null && <p role="status">本次已清除 {count} 条记录的正文与引用。</p>}
      {confirming ? <div className="notice warning between"><span>确认清除{session ? '本人此会话中' : '本店超过 ' + days + ' 天的'}已结束记录的正文与引用？每次最多 500 条。</span>
        <div className="actions"><button disabled={action.busy} onClick={keep}>保留</button><button className="danger" onClick={execute} disabled={action.busy}>确认清除</button></div></div> :
        <div><button className="small danger" onClick={confirm} disabled={!session && (!Number.isInteger(Number(days)) || Number(days)<1 || Number(days)>3650)}>{session ? '清除本人会话' : '清除到期正文'}</button></div>}
    </div></details>
}
