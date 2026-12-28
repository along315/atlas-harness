import { useState, type ChangeEvent, type FormEvent } from 'react'
import { BookOpenCheck, Check, History, NotebookPen, RefreshCw, RotateCcw, Save, Sparkles, X } from 'lucide-react'
import { date, post, Reading, useAction, useResource, type List } from './RuntimeKit'

type ExampleRef = { id:string; version:number }
type Example = { id:string; question:string; product_id:string; answer:string; reason:string; active_version:number|null; versions:{version:number;summary:string}[] }
type Edition = {
  version:number; summary:string; status:'draft'|'approved'|'rejected'; manual:boolean; provider:string; model:string
  examples:ExampleRef[]; based_on:number|null; created_at:string; reviewer:string|null; reviewed_at:string|null; valid:boolean
}
type Book = { product_id:string; revision:number; active_version:number|null; versions:Edition[]; eligible_count:number; effective:boolean; has_more:boolean }
type Props = {
  initial:string; review:boolean; provider?:string; model?:string; debug:(product:string,question:string)=>void
}
const states = {draft:'待审核',approved:'已批准',rejected:'已驳回'}
const providers:Record<string,string> = {offline:'离线规则归纳',cli:'本机模型',appkey:'外部模型',ark:'火山方舟',gateway:'模型网关',manual:'人工修订'}

/** 将学习提供方编码转换为文字。参数为可选的字符串，返回名称，未知值保留原文，无异常。 */
export function learningName(provider?:string) { return provider ? providers[provider] ?? provider : '未返回归纳配置' }

/** 仅在展开时读取被引用的示范版本。参数 source 为 ExampleRef，product 为商品字符串，返回证据区，读取失败就地提示。 */
function Source({source,product}:{source:ExampleRef;product:string}) {
  const [show,setShow] = useState(false)
  const row = useResource<Example>(show ? '/api/demonstrations/'+encodeURIComponent(source.id) : '')
  const demo = !row.error && row.data?.product_id===product && row.data.id===source.id ? row.data : undefined
  const version = demo?.versions.find(/** 标定归纳时使用的版本。参数为版本对象，返回匹配布尔值，无异常。 */
    item=>item.version===source.version)
  /** 切换单个引用。无参数、返回值及异常。 */
  function toggle() { setShow(!show) }
  return <div className="book-source">
    <button className="link" aria-expanded={show} onClick={toggle}>{show?'收起示范':'核对示范'} · {source.id} · v{source.version}</button>
    {show && <><Reading state={row}/>{demo && version ? <div className="inset stack">
      <div className="between"><strong>{demo.question}</strong><span className={'badge '+(demo.active_version===source.version?'success':'warning')}>
        {demo.active_version===source.version?'当前生效':'已非生效版'}</span></div>
      <dl className="kv"><dt>参考答案</dt><dd>{demo.answer}</dd><dt>示范原因</dt><dd>{demo.reason}</dd>
        <dt>引用归纳</dt><dd>{version.summary}</dd></dl>
    </div> : row.data && <p className="error">引用版本无法核对。</p>}</>}
  </div>
}

/** 管理单个商品总纲。参数包括商品标识字符串、角色授权和运行配置 Props，返回版本区，请求异常由状态栏显示。 */
function Versions({product,review,provider,model,debug}:{product:string}&Omit<Props,'initial'>) {
  const root = '/api/playbooks/'+encodeURIComponent(product)
  const [offset,move] = useState(0)
  const limit = 8
  const state = useResource<Book>(root+'?limit='+limit+'&offset='+offset)
  const action = useAction()
  const [draft,edit] = useState<{revision:number;summary:string}>()
  const book = state.data?.product_id===product ? state.data : undefined
  const blocked = !book || state.loading || !!state.error || action.busy
  const eligible = !!book && book.eligible_count>0
  const stale = draft && draft.revision!==book?.revision
  const automatic = !!provider && ['offline','cli','appkey','ark','gateway'].includes(provider)
  /** 写入一项操作，绑定当前修订。参数为接口后缀、请求对象和结果文案字符串，返回空，错误保留在操作区。 */
  function write(route:'versions'|'review',body:object,message:string) {
    if (blocked || !book) return
    const revision = draft?.revision ?? book.revision
    /** 写入后重新读取来源有效性，不以请求成功推断已生效。无参数，返回 Promise<void>，失败抛接口异常。 */
    async function submit() {
      try {
        await post<Book>(root+'/'+route,{ ...body, revision })
        edit(undefined)
        // 新版总是追加到最前，保留旧偏移会令新建成功的草稿不可见。
        if (route==='versions') move(0)
      } finally {
        // 版本冲突或响应中断时同样回查，不让用户在旧指针上继续审批。
        state.refresh()
      }
    }
    void action.run(submit,message)
  }
  /** 以服务端批准的示范为输入自动归纳。无参数、返回值或异常。 */
  function generate() { if (automatic && eligible && !draft) write('versions',{},'已生成总纲草稿，等待审核。') }
  /** 查看较新一页总纲。无参数、返回值及异常。 */
  function newer() { move(Math.max(0,offset-limit)) }
  /** 查看较早一页总纲。无参数、返回值及异常。 */
  function older() { move(offset+limit) }
  /** 只在首页从有效草稿或生效版建立可编辑副本。无参数、返回值及异常。 */
  function begin() {
    if (!book || !eligible || offset) return
    const base = book.versions.find(/** 不复用已回退、来源过期或驳回的内容。参数为 Edition，返回布尔值，无异常。 */
      item=>item.valid && (item.status==='draft' || item.version===book.active_version))
    edit({revision:book.revision,summary:base?.summary ?? ''}); action.clear()
  }
  /** 保留人工改写及原修订号。参数 event 为文本域变更事件，无返回值及异常。 */
  function update(event:ChangeEvent<HTMLTextAreaElement>) { if (draft) edit({...draft,summary:event.target.value}) }
  /** 提交前校验本地草稿修订。参数 event 为表单提交事件，无返回值，异常交给操作区。 */
  function save(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (draft && !stale && eligible && draft.summary.trim().length>=2) write('versions',{summary:draft.summary.trim()},'人工总纲已保存为待审版本。')
  }
  /** 关闭编辑并清除旧提示。无参数、返回值及异常。 */
  function cancel() { edit(undefined); action.clear() }
  /** 用当前商品打开空白调试，不产生模型调用。无参数、返回值及异常。 */
  function verify() { debug(product,'') }
  /** 展示归纳证据、状态和允许的操作。参数 item 为 Edition，返回时间线节点，无异常。 */
  function edition(item:Edition) {
    const active = book?.active_version===item.version
    const effective = active && book?.effective && item.valid
    /** 提交已选版本的生命周期决定。参数为按钮点击事件，无返回值，接口异常由操作区处理。 */
    function decide(event:React.MouseEvent<HTMLButtonElement>) {
      if (!review || draft) return
      write('review',{decision:event.currentTarget.value,version:item.version},'已记录总纲审核决定。')
    }
    return <li key={item.version} className={effective?'success':!item.valid?'danger':'info'}>
      <div className="between"><strong>v{item.version} · {item.manual?'人工修订':item.provider==='manual'?'保留人工内容':learningName(item.provider)}</strong>
        <span className={'badge '+(effective?'success':!item.valid?'danger':item.status==='draft'?'warning':'neutral')}>
          {effective?'生效中':active?'来源失效':states[item.status]}</span></div>
      <small>{date(item.created_at)}{item.model && ' · '+item.model}{item.based_on!=null && ' · 基于 v'+item.based_on}</small>
      <p className="book-copy">{item.summary}</p>
      {!item.valid && <p className="error">示范来源已变更，当前版本不能生效。</p>}
      {item.reviewer && <small>审核人 {item.reviewer}{item.reviewed_at && ' · '+date(item.reviewed_at)}</small>}
      {item.examples.map(/** 按示范编号和引用版本渲染。参数为 ExampleRef，返回来源节点，无异常。 */
        source=><Source key={source.id+':'+source.version} source={source} product={product}/>)}
      {review && !draft && <div className="actions">
        {item.status==='draft' && <><button className="small primary" value="approve" disabled={blocked || !item.valid} onClick={decide}><Check/>批准总纲</button>
          <button className="small danger" value="reject" disabled={blocked} onClick={decide}><X/>驳回总纲</button></>}
        {active && <button className="small danger" value="disable" disabled={blocked} onClick={decide}>停用总纲</button>}
        {!active && item.status==='approved' && <button className="small" value="rollback" disabled={blocked || !item.valid} onClick={decide}><RotateCcw/>回退至 v{item.version}</button>}
      </div>}
    </li>
  }
  return <section className="panel stack" aria-label="商品总纲">
    <div className="between"><h2><BookOpenCheck/> {product}</h2><button className="small" disabled={action.busy || state.loading} onClick={state.refresh}><RefreshCw/>刷新总纲</button></div>
    <Reading state={state}/>{state.data && !book && <p className="error" role="alert">返回商品与所选商品不一致。</p>}
    {book && <>
      <div className="between"><span>已生效示范 {book.eligible_count} 条 · 修订 {book.revision}</span>
        <span className={'badge '+(book.effective?'success':'neutral')}>{book.effective?'生效总纲 v'+book.active_version:'无生效总纲'}</span></div>
      <div className="inset stack"><small>{learningName(provider)}{model && ' · '+model}</small>
        {!eligible && <p>当前商品没有已生效的示范，请先完成示范审核。</p>}
        {!draft && <div className="actions"><button className="primary" disabled={blocked || !eligible || !automatic} onClick={generate}><Sparkles/>自动归纳总纲</button>
          {!offset && <button disabled={blocked || !eligible} onClick={begin}><NotebookPen/>人工编写总纲</button>}
          {book.effective && <button disabled={blocked} onClick={verify}>带入调试</button>}</div>}
        {draft && <form className="stack" onSubmit={save}><label>总纲正文<textarea rows={6} value={draft.summary} onChange={update} disabled={action.busy} required minLength={2} maxLength={1200}/></label>
          {stale && <p className="error">修订已变化，请保留所需文字后取消编辑，核对最新版本。</p>}
          <div className="actions"><button type="button" onClick={cancel} disabled={action.busy}>取消编辑</button>
            <button className="primary" disabled={blocked || !eligible || stale || draft.summary.trim().length<2}><Save/>保存总纲草稿</button></div>
        </form>}
        {action.busy && <p role="status">正在处理总纲，请等待服务端返回…</p>}{action.notice}</div>
      <h3><History size={17}/> 版本与示范来源</h3>
      {(!!offset || book.has_more) && <div className="pagination">
        <button disabled={blocked || !!draft || !offset} onClick={newer}>较新版本</button>
        <span>第 {offset/limit+1} 页</span>
        <button disabled={blocked || !!draft || !book.has_more} onClick={older}>较早版本</button>
      </div>}
      {book.versions.length ? <ol className="timeline">{book.versions.map(edition)}</ol> : <p className="muted">尚未创建总纲。</p>}
    </>}
  </section>
}

/** 按商品查看专家总纲，支持从示范和输入框定位。参数为 Props，返回总纲工作台，读取异常由对应区块显示。 */
export function Playbook({initial,...props}:Props) {
  const [product,select] = useState(initial)
  const [offset,move] = useState(0)
  const list = useResource<List<Example>>('/api/demonstrations?limit=21&offset='+offset)
  // 每页只读有限示范并在本页内合并商品，也允许直接输入未出现在本页的编码。
  const products = new Map<string,string>()
  for (const row of list.data?.items.slice(0,20) ?? []) if (!products.has(row.product_id)) products.set(row.product_id,row.question)
  /** 从合法输入定位产品。参数 event 为表单提交事件，无返回值及异常。 */
  function lookup(event:FormEvent<HTMLFormElement>) { event.preventDefault(); select(String(new FormData(event.currentTarget).get('product')).trim()) }
  /** 从示范中选择商品。参数 event 为按钮点击事件，无返回值及异常。 */
  function open(event:React.MouseEvent<HTMLButtonElement>) { select(event.currentTarget.value) }
  /** 回看前一页。无参数、返回值及异常。 */
  function prev() { move(Math.max(0,offset-20)) }
  /** 读取下一页。无参数、返回值及异常。 */
  function next() { move(offset+20) }
  return <><div className="page-head"><div><h1>专家总纲</h1><p>按商品汇总已批准的示范，复核归纳结果和实际生效的来源。</p></div></div>
    <div className="split left-narrow"><section className="panel stack">
      <form className="stack" onSubmit={lookup} key={product}><label>商品编码<input name="product" defaultValue={product} required pattern="[A-Za-z0-9][A-Za-z0-9_\-]{0,63}"/></label>
        <button>查看总纲</button></form><h3>从示范选择商品</h3><Reading state={list}/>
      {Array.from(products).map(/** 以本页商品和示例问题生成选择项。参数为字符串二元组，返回按钮，无异常。 */
        ([code,question])=><button className="list-item" key={code} value={code} onClick={open} aria-current={product===code}>
          <strong>{code}</strong><small>{question}</small></button>)}
      {!list.loading && !list.error && !products.size && <p className="muted">本页暂无示范。</p>}
      <div className="pagination"><button disabled={!offset || list.loading} onClick={prev}>上一页</button>
        {offset/20+1}<button disabled={(list.data?.items.length ?? 0)<=20 || list.loading} onClick={next}>下一页</button></div>
    </section>{product ? <Versions key={product} product={product} {...props}/> : <section className="panel empty">输入商品编码或从已有示范中选择。</section>}</div></>
}
