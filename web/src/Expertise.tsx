import { useState, type ChangeEvent, type FormEvent } from 'react'
import { Check, ChevronRight, GitBranch, NotebookPen, Plus, RefreshCw, RotateCcw, Save, Search, X } from 'lucide-react'
import { Reading, date, post, useAction, useResource, type List } from './RuntimeKit'

type Ticket = { id: string; run_id: string; product_id: string; question: string; reason: string; status: string; created_at: string; demonstration_id: string | null }
type Version = { version: number; summary: string; status: string; manual: boolean; created_at: string; reviewer: string | null }
type Demo = { id: string; question: string; answer: string; reason: string; product_id: string; ticket_id: string | null; revision: number; active_version: number | null; versions: Version[]; created_at: string }
type Props = { openBook:(code:string)=>void; page: string; setPage: (page: string) => void; ticketId: string; review: boolean; openRun: (id: string) => void }
const causes: Record<string, string> = {
  no_source:'没有可核实的资料', human:'主动转人工', handoff:'已申请转人工处理', step_limit:'决策步数耗尽', call_limit:'工具调用预算耗尽',
  retry_limit:'重试次数已用完', token_limit:'令牌预算耗尽', deadline:'超过总执行时间', timeout:'工具超时', unsafe:'触发安全策略',
  forbidden:'未获授权', safety_unavailable:'风控服务暂不可用', configuration:'模型配置不完整', unavailable:'关联服务暂不可用',
  provider_error:'决策请求异常', source_changed:'来源版本已变更', partial:'部分资料不可用',
}
const labels: Record<string, string> = { open: '待处理', resolved: '已解决', draft: '待审核', approved: '已批准', rejected: '已驳回' }

/** 将表单字段裁剪为空白已去除的字符串。参数为表单数据和字段名字符串，返回字符串，无异常。 */
function field(data: FormData, name: string) { return String(data.get(name) ?? '').trim() }

/** 新建独立示范或从工单补录。参数为可选工单和创建后跳转方法，返回表单，接口异常在表单内提示。 */
function Create({ ticket, created }: { ticket?: Ticket; created: (id: string) => void }) {
  const action = useAction()
  /** 收集人工录入的三个要素。参数为表单提交事件，无返回值，错误进入操作状态。 */
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    /** 将示范与工单在同一次请求中关联。无参数，返回 Promise<void>，校验或保存失败抛出异常。 */
    async function save() {
      const input = { question: field(data,'question'), product_id: field(data,'product'), answer: field(data,'answer'), reason: field(data,'reason') }
      if (Object.values(input).includes('')) throw new Error('请完整填写问题、商品编码、参考答案和原因。')
      const demo = await post<Demo>('/api/demonstrations', { ...input, ticket_id: ticket?.id })
      created(demo.id)
    }
    void action.run(save)
  }
  return <form className="stack" onSubmit={submit}>
    <h2><NotebookPen size={18}/> {ticket ? '补录专家示范' : '新增专家示范'}</h2>
    <label>商品编码<input name="product" required defaultValue={ticket?.product_id ?? ''} pattern="[A-Za-z0-9][A-Za-z0-9_\-]{0,63}" readOnly={!!ticket} maxLength={64}/></label>
    <label>问题<textarea name="question" minLength={2} maxLength={800} required defaultValue={ticket?.question} readOnly={!!ticket} rows={2}/></label>
    <label>参考答案<textarea name="answer" minLength={2} maxLength={600} required rows={3} placeholder="输入可复用的答复，不包含报价或敏感信息"/></label>
    <label>示范原因<textarea name="reason" minLength={2} maxLength={400} required rows={2} placeholder="说明如何判断和处理同类问题"/></label>
    {action.notice}<div className="form-actions"><button disabled={action.busy} className="primary"><Save/>{ticket ? '保存示范并结单' : '生成示范草稿'}</button></div>
  </form>
}

/** 管理示范的历史版本、人工修订和审核。参数为示范编号、审核权限与列表刷新函数，返回详情，错误由操作提示呈现。 */
function Versions({ id, review, reload, openBook }: { openBook:(code:string)=>void; id: string; review: boolean; reload: () => void }) {
  const path = '/api/demonstrations/' + encodeURIComponent(id)
  const detail = useResource<Demo>(path)
  const demo = detail.data
  const action = useAction()
  const [draft, setDraft] = useState<{ value: string; revision: number }>()
  const blocked = action.busy || detail.loading || !!detail.error
  /** 刷新当前详情与队列。无参数、返回值和异常。 */
  function refresh() { detail.refresh(); reload() }
  /** 查看同商品总纲。无参数、返回值及异常。 */
  function book() { if (demo) openBook(demo.product_id) }
  /** 提交带乐观锁的操作。参数为路径片段、请求对象和操作说明字符串，无返回值，接口错误由提示区捕获。 */
  function update(route: string, body: object, message: string) {
    /** 使用编辑时快照，避免别人审核后被旧草稿覆盖。无参数，返回 Promise<void>，接口错误向上传递。 */
    async function save() {
      try {
        await post(path + route, { revision: demo?.revision, ...body })
        setDraft(undefined)
      } finally {
        // 同事已审核或响应丢失时回读修订，保留尚未提交成功的人工编辑。
        refresh()
      }
    }
    void action.run(save, message)
  }
  /** 由服务端重新归纳。无参数、返回值和异常。 */
  function generate() { update('/versions', {}, '已完成归纳，当前生效版本以回读结果为准。') }
  /** 编辑最新归纳。无参数、返回值和异常。 */
  function edit() { if (demo) setDraft({ value: demo.versions[0]?.summary ?? demo.answer, revision: demo.revision }) }
  /** 丢弃未提交的编辑。无参数、返回值和异常。 */
  function cancel() { setDraft(undefined); action.clear() }
  /** 修改草稿。参数为输入事件，无返回值和异常。 */
  function change(event: ChangeEvent<HTMLTextAreaElement>) { if (draft) setDraft({ ...draft, value: event.target.value }) }
  /** 以打开编辑器时的版本号提交。无参数、返回值和异常。 */
  function submit() { if (draft) update('/versions', { summary: draft.value.trim(), revision: draft.revision }, '已保存人工修订。') }
  /** 展示某版归纳可执行的审核动作。参数为版本对象，返回列表项，无异常。 */
  function version(item: Version) {
    const active = item.version === demo?.active_version
    /** 提交批准决定。无参数、返回值和异常。 */
    function approve() { update('/review', { decision:'approve', version:item.version }, '示范已批准。') }
    /** 提交驳回决定。无参数、返回值和异常。 */
    function reject() { update('/review', { decision:'reject', version:item.version }, '示范已驳回。') }
    /** 停用当前经验并退出检索。无参数、返回值和异常。 */
    function disable() { update('/review', { decision:'disable', version:item.version }, '当前版本已停用。') }
    /** 切换到曾经批准的版本。无参数、返回值和异常。 */
    function rollback() { update('/review', { decision:'rollback', version:item.version }, '已回退到 v' + item.version + '。') }
    return <li key={item.version} className={active ? 'success' : ''}>
      <div className="between"><div className="row"><strong>v{item.version} · {item.manual ? '人工修订' : '规则摘编'}</strong>
        <span className={'badge ' + (active ? 'success' : item.status === 'draft' ? 'warning' : 'neutral')}>{active ? '生效中' : labels[item.status] ?? item.status}</span></div>
        <small>{date(item.created_at)}</small></div>
      <p className="prose">{item.summary}</p>{item.reviewer && <small>审核人 · {item.reviewer}</small>}
      {review && !draft && <div className="actions">
        {item.status === 'draft' && <><button className="small primary" disabled={blocked} onClick={approve}><Check/>批准生效</button>
          <button className="small danger" disabled={blocked} onClick={reject}><X/>驳回</button></>}
        {active && <button className="small danger" disabled={blocked} onClick={disable}>停用此版</button>}
        {item.status === 'approved' && !active && <button className="small" disabled={blocked} onClick={rollback}><RotateCcw/>回退到此版</button>}
      </div>}
    </li>
  }
  return <div className="stack"><Reading state={detail}/>{demo && <>
    <div className="between"><h2>{demo.question}</h2><button className="small" onClick={refresh} disabled={blocked && !detail.error}><RefreshCw/>重新读取</button></div>
    <div className="inset"><small>参考答案 · {demo.product_id}</small><p>{demo.answer}</p><small>示范原因</small><p>{demo.reason}</p>
      {demo.ticket_id && <small>工单 · {demo.ticket_id}</small>}</div>
    <div className="between"><small>示范修订 {demo.revision} · {demo.active_version?'当前生效 v'+demo.active_version:'暂无生效版本'}</small>
      <button className="small" disabled={blocked || !!draft} onClick={book}>查看商品总纲<ChevronRight/></button></div>
    <div className="between"><strong><GitBranch size={16}/> 归纳版本</strong>
      {!draft && <div className="actions"><button className="small" disabled={blocked} onClick={generate}>重新归纳</button>
        <button className="small" disabled={blocked} onClick={edit}><NotebookPen/>人工修订</button></div>}</div>
    {draft && <><label className="field">归纳内容<textarea minLength={2} maxLength={600} value={draft.value} rows={4} onChange={change}/></label>
      {draft.revision !== demo.revision && <p className="notice warning">版本已变化。请先复制需要保留的内容，再取消并重新编辑。</p>}
      <div className="form-actions"><button disabled={action.busy} onClick={cancel}>取消</button>
        <button disabled={blocked || draft.revision !== demo.revision || draft.value.trim().length < 2} className="primary" onClick={submit}>保存新版本</button></div></>}
    {action.notice}<ol className="timeline">{demo.versions.map(version)}</ol>
  </>}</div>
}

/** 管理专家协作队列。参数为当前页面、定位工单、权限和跳转方法，返回按业务状态筛选的双栏工作区，无异常。 */
export function Expertise({ openBook, page, setPage, ticketId, review, openRun }: Props) {
  const tickets = page === '转人工工单'
  const [chosen, setChosen] = useState(ticketId)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('')
  const [linked, setLinked] = useState(false)
  const [offset, setOffset] = useState(0)
  const [lastPage, setLastPage] = useState(page)
  // 导航切换时清空上个队列的过滤，避免同一标识被用于不同资源。
  if (page !== lastPage) { setLastPage(page); setOffset(0); setQuery(''); setFilter(''); if (tickets) setChosen(ticketId); else if (!linked) setChosen(''); setLinked(false) }
  const list = useResource<List<Ticket | Demo>>((tickets ? '/api/tickets' : '/api/demonstrations') + '?limit=31&offset=' + offset + (tickets && filter ? '&status=' + filter : ''))
  /** 向前翻页。无参数、返回值和异常。 */
  function prev() { setOffset(Math.max(0,offset-30)); if (!tickets || chosen!==ticketId) setChosen('') }
  /** 向后翻页。无参数、返回值和异常。 */
  function next() { setOffset(offset+30); if (!tickets || chosen!==ticketId) setChosen('') }
  /** 根据问题、商品、标识与待审状态筛选。参数为工单或示范对象，返回布尔值，无异常。 */
  function match(item: Ticket | Demo) {
    const status = 'status' in item ? item.status : item.versions[0]?.status
    return (!filter || status === filter) && [item.question,item.id,item.product_id].join(' ').toLowerCase().includes(query.trim().toLowerCase())
  }
  const items = (list.data?.items ?? []).slice(0,30).filter(match)
  /** 查找手动选择的记录。参数为队列项，返回布尔值，无异常。 */
  function picked(item: Ticket | Demo) { return item.id === chosen }
  // 从运行或工单跳来时，关联记录可能已不在第一页，不能悄悄打开另一条记录供编辑。
  const target = items.find(picked)
  const current = chosen ? target : items[0]
  const demoId = !tickets && chosen && chosen !== 'new' ? chosen : current?.id
  const creating = chosen === 'new' && !tickets
  /** 切换到示范详情。参数为示范编号字符串，无返回值和异常。 */
  function created(id: string) { setLinked(tickets); setChosen(id); setOffset(0); setFilter(''); setQuery(''); setPage('专家示范'); list.refresh() }
  /** 新建示范。无参数、返回值和异常。 */
  function create() { setChosen('new') }
  /** 更新关键词。参数为输入事件，无返回值和异常。 */
  function search(event: ChangeEvent<HTMLInputElement>) { setChosen(''); setQuery(event.target.value) }
  /** 更新队列状态。参数为下拉事件，无返回值和异常。 */
  function select(event: ChangeEvent<HTMLSelectElement>) { setChosen(''); setOffset(0); setFilter(event.target.value) }
  /** 显示队列记录。参数为工单或示范，返回选择按钮，无异常。 */
  function row(item: Ticket | Demo) {
    /** 选择记录。无参数、返回值和异常。 */
    function choose() { setChosen(item.id) }
    const status = 'status' in item ? item.status : item.versions[0]?.status
    return <button key={item.id} className="list-item stack" aria-current={!creating && current === item} onClick={choose}>
      <span className="between"><span className="badge neutral">{labels[status] ?? status}</span><small>{date(item.created_at)}</small></span>
      <strong>{item.question}</strong><small>{item.product_id}{'active_version' in item && item.active_version ? ' · 生效 v' + item.active_version : ''}</small></button>
  }
  /** 渲染工单与关联运行。参数为工单对象，返回工单处理元素，无异常。 */
  function ticket(item: Ticket) {
    /** 打开关联运行。无参数、返回值和异常。 */
    function trace() { openRun(item.run_id) }
    /** 打开已有示范。无参数、返回值和异常。 */
    function view() { if (item.demonstration_id) created(item.demonstration_id) }
    return <div className="stack" key={item.id}><div className="between"><h2>{item.question}</h2><button className="link" onClick={trace}>查看原运行<ChevronRight/></button></div>
      <p className="inset">{causes[item.reason] ?? item.reason}<br/><small>工单 · {item.id}</small></p>
      {item.status === 'open' ? <Create ticket={item} created={created}/> : item.demonstration_id && <button onClick={view}>查看关联示范</button>}</div>
  }
  return <><div className="page-head"><div><h1>{page}</h1><p>{tickets ? '核对转人工原因，补录参考答案后交给审核人员。' : '修订归纳内容，跟踪每个版本的审核和生效状态。'}</p></div>
    <div className="actions"><button onClick={list.refresh}><RefreshCw/>刷新</button>{!tickets && <button className="primary" onClick={create}><Plus/>新增示范</button>}</div></div>
    <Reading state={list}/><div className="split left-narrow"><section className="panel stack">
      <label className="search"><Search/><input value={query} onChange={search} aria-label="搜索问题" placeholder="本页问题、商品或编号"/></label>
      <select value={filter} onChange={select} aria-label="队列状态"><option value="">全部状态</option>{tickets ?
        <><option value="open">待处理</option><option value="resolved">已解决</option></> :
        <><option value="draft">最新待审核</option><option value="approved">最新已批准</option><option value="rejected">最新已驳回</option></>}</select>
      <div className="list queue">{items.map(row)}{!items.length && !list.loading && <p className="muted">没有匹配记录。</p>}</div>
      <div className="pagination"><button className="small" disabled={!offset || list.loading} onClick={prev}>上一页</button>
        {offset/30 + 1}<button className="small" disabled={(list.data?.items.length ?? 0)<=30 || list.loading} onClick={next}>下一页</button></div></section>
      <section className="panel">{creating ? <Create created={created}/> : current && 'run_id' in current ? ticket(current) : !tickets && demoId ?
        <Versions openBook={openBook} id={demoId} key={demoId} review={review} reload={list.refresh}/> : <div className="empty">{tickets ? chosen ? '目标不在本页，请翻页或另选工单。' : '暂无工单可处理。' : '选择示范或新增一条专家经验。'}</div>}</section></div></>
}
