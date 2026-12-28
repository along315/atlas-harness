import { useState, type FormEvent } from 'react'
import { BookOpen, ChevronLeft, ChevronRight, Package, Pencil, Play, Plus, RefreshCw, Save } from 'lucide-react'
import { api } from './api'
import { date, post, Reading, useAction, useResource, type List } from './RuntimeKit'

type Product = { product_id: string; title: string; enabled: boolean; revision: number }
type Reference = { id: string; version: number; question: string; text: string; approved: boolean; created_at: string }
type Page<T> = List<T> & { more: boolean }
type Debug = (product: string, question: string) => void
const root = '/api/local/products'
const pageSize = 12

/** 按 offset（整数偏移）、more（是否还有下一页）和 move（翻页回调）渲染页码，返回导航元素或空值，无异常。 */
function Pager({ offset, more, move }: { offset:number; more:boolean; move:(offset:number)=>void }) {
  /** 返回上一页。无参数、返回值或异常。 */
  function previous() { move(Math.max(0, offset - pageSize)) }
  /** 前进一页。无参数、返回值或异常。 */
  function next() { move(offset + pageSize) }
  if (!offset && !more) return null
  return <div className="pagination"><button disabled={!offset} onClick={previous}><ChevronLeft/>上一页</button>
    第 {offset / pageSize + 1} 页<button disabled={!more} onClick={next}>下一页<ChevronRight/></button></div>
}

/** 按 path（知识地址字符串）读取只读的历史版本，返回可翻页列表，请求异常显示在列表内。 */
function Revisions({path}:{path:string}) {
  const [offset,move] = useState(0)
  const rows = useResource<Page<Reference>>(path + '/history?limit=' + pageSize + '&offset=' + offset)
  /** 将 item（知识版本）渲染成带日期的历史记录，返回元素，无异常。 */
  function version(item:Reference) {
    return <div className="inset" key={item.version}><small>v{item.version} · {date(item.created_at)} · {item.approved ? '已发布' : '未发布'}</small>
      <strong>{item.question}</strong><p>{item.text}</p></div>
  }
  return <div className="stack"><Reading state={rows}/>{rows.data?.items.map(version)}
    <Pager offset={offset} more={!!rows.data?.more} move={move}/></div>
}

/** 维护选中的商品及其知识。参数 code 为商品编码，updated 为列表重读函数，debug 为调试跳转函数，返回工作区元素，无外抛异常。 */
function Knowledge({code,updated,debug}:{code:string; updated:()=>void; debug:Debug}) {
  const path = root + '/' + encodeURIComponent(code)
  const [offset,move] = useState(0)
  const [editing, edit] = useState<Reference | 'new'>()
  const [history,show] = useState('')
  const [renaming,rename] = useState(false)
  const action = useAction()
  const rows = useResource<Page<Reference> & {product:Product}>(path + '/references?limit=' + pageSize + '&offset=' + offset)
  const item = rows.data?.product
  /** 重新读取目录及当前版本，无参数、返回值或异常。 */
  function refresh() { rows.refresh(); updated() }
  /** 进入改名与启停表单，无参数、返回值或异常。 */
  function openProduct() { rename(true); edit(undefined); action.clear() }
  /** 创建空白草稿，无参数、返回值或异常。 */
  function create() { edit('new'); rename(false); show(''); action.clear() }
  /** 关闭当前表单，无参数、返回值或异常。 */
  function cancel() { rename(false); edit(undefined); action.clear() }
  /** 读取 event（表单提交事件）中的标题与状态，返回空值，失败由操作栏显示。 */
  function saveProduct(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!item) return
    const data = new FormData(event.currentTarget)
    const body = {title:data.get('title'),enabled:data.has('enabled'),revision:item.revision}
    /** 按最后读取的修订号更新商品，无参数，返回 Promise<void>，冲突或断线抛接口异常。 */
    async function write() {
      await api(path,{method:'PUT',body:JSON.stringify(body)})
      rename(false); refresh()
    }
    void action.run(write,'商品已更新。')
  }
  /** 收集 event（提交事件）的人工资料，返回空值，冲突及校验错误留在当前表单。 */
  function saveReference(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const body = {question:data.get('question'),text:data.get('text'),approved:data.has('approved')}
    const original = editing
    /** 将新增或修订请求提交给当前商品，无参数，返回 Promise<void>，失败抛接口异常。 */
    async function write() {
      if (!original) return
      if (original === 'new') await post(path + '/references',body)
      else await api(path + '/references/' + original.id,{method:'PUT',body:JSON.stringify({...body,version:original.version})})
      edit(undefined); move(0); rows.refresh()
    }
    void action.run(write,body.approved ? '已发布当前版本。' : '已保存，当前版本不参与检索。')
  }
  /** 展示 row（知识引用对象），返回带版本、修订和调试操作的卡片，无异常。 */
  function card(row:Reference) {
    /** 打开当前引用的编辑表单，无参数、返回值或异常。 */
    function revise() { edit(row); rename(false); show(''); action.clear() }
    /** 切换历史版本，无参数、返回值或异常。 */
    function toggle() { show(history === row.id ? '' : row.id) }
    /** 带入当前商品与问题，不自动发起推理，无参数、返回值或异常。 */
    function run() { debug(code,row.question) }
    return <div className="list-item stack" key={row.id}>
      <div className="between"><strong>{row.question}</strong><span className={'badge ' + (row.approved?'success':'neutral')}>{row.approved?'已发布':'未发布'} · v{row.version}</span></div>
      <p>{row.text}</p><div className="between"><small>{date(row.created_at)}</small><div className="actions">
        <button className="link" onClick={toggle}>{history===row.id?'收起记录':'版本记录'}</button>
        <button className="small" disabled={action.busy} onClick={revise}><Pencil/>修订</button>
        {row.approved && item?.enabled && <button className="small" onClick={run}><Play/>带入调试</button>}
      </div></div>
      {history===row.id && <Revisions path={path+'/references/'+row.id}/>}
    </div>
  }
  const draft = editing === 'new' ? undefined : editing
  return <section className="panel stack"><Reading state={rows}/>
    {item && <><div className="between"><div><h2><BookOpen/> {item.title}</h2><small>{code} · {item.enabled?'已启用':'已停用'} · v{item.revision}</small></div>
      <div className="actions"><button className="small" disabled={action.busy} onClick={openProduct}>编辑商品</button>
        <button className="small primary" disabled={action.busy} onClick={create}><Plus/>新增知识</button></div></div>
      {renaming && <form key={item.revision} className="inset stack" onSubmit={saveProduct}>
        <label>商品名称<input required minLength={2} maxLength={120} name="title" defaultValue={item.title}/></label>
        <label className="check"><input name="enabled" type="checkbox" defaultChecked={item.enabled}/>启用此商品</label>
        <div className="actions"><button type="button" disabled={action.busy} onClick={cancel}>取消</button>
          <button className="primary" disabled={action.busy}><Save/>保存商品</button></div>
      </form>}
      {editing && <form key={draft?.id ?? 'new'} className="inset stack" onSubmit={saveReference}>
        <h2>{draft ? '修订知识 · v'+draft.version : '新增知识'}</h2>
        <label>匹配问题<input name="question" required minLength={2} maxLength={400} defaultValue={draft?.question}/></label>
        <label>引用正文<textarea name="text" rows={4} required minLength={2} maxLength={1200} defaultValue={draft?.text}/></label>
        <label className="check"><input type="checkbox" name="approved" defaultChecked={draft?.approved}/>已审核并发布此版本</label>
        <div className="actions"><button type="button" disabled={action.busy} onClick={cancel}>取消</button>
          <button className="primary" disabled={action.busy}><Save/>保存知识</button></div>
      </form>}
      {action.notice}
      {rows.data?.items.map(card)}
      {!rows.data?.items.length && !editing && <div className="empty">此商品尚无知识记录</div>}
      <Pager offset={offset} more={!!rows.data?.more} move={move}/>
    </>}
  </section>
}

/** 显示本店管理员目录，debug 为携带商品和问题的跳转函数，返回工作台元素，请求失败就地展示。 */
export function Catalog({debug}:{debug:Debug}) {
  const [offset,move] = useState(0)
  const [selected,select] = useState('')
  const [adding,add] = useState(false)
  const rows = useResource<Page<Product>>(root + '?limit=' + pageSize + '&offset=' + offset)
  const chosen = selected || rows.data?.items[0]?.product_id || ''
  const action = useAction()
  /** 打开商品登记，无参数、返回值或异常。 */
  function begin() { add(true); action.clear() }
  /** 取消商品登记，无参数、返回值或异常。 */
  function cancel() { add(false); action.clear() }
  /** 切换到整数偏移量 value 对应的商品页，返回空值，无异常。 */
  function next(value:number) { select(''); move(value) }
  /** 读取 event（表单提交事件）并登记商品，无返回值，错误在页面内展示。 */
  function create(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    /** 按会话店铺提交商品，无参数，返回 Promise<void>，重复编号等错误向操作栏传递。 */
    async function save() {
      const added = await post<Product>(root,{product_id:data.get('code'),title:data.get('title')})
      select(added.product_id); rows.refresh(); add(false)
    }
    void action.run(save)
  }
  /** 展示单个 row（商品对象），返回选择按钮，无异常。 */
  function option(row:Product) {
    /** 切换商品，无参数、返回值或异常。 */
    function open() { select(row.product_id); cancel() }
    return <button key={row.product_id} className={'list-item '+(chosen===row.product_id?'selected':'')} onClick={open}>
      <strong>{row.title}</strong><small>{row.product_id} · {row.enabled?'已启用':'已停用'}</small></button>
  }
  return <><div className="page-head"><div><h1>商品与知识</h1><p>维护本店商品与可用于咨询答复的本地资料。</p></div>
    <button onClick={rows.refresh}><RefreshCw/>刷新目录</button></div>
    <div className="split left-narrow"><section className="panel stack"><div className="between"><h2><Package/> 本店商品</h2>
      <button className="small primary" onClick={begin}><Plus/>登记商品</button></div>
      <Reading state={rows}/>
      {(adding || (!rows.loading && !rows.error && !chosen && !offset)) && <form className="stack" onSubmit={create}>
        <label>商品编码<input name="code" required maxLength={64} pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]*"/></label>
        <label>商品名称<input name="title" required minLength={2} maxLength={120}/></label>
        <div className="actions">{chosen && <button type="button" onClick={cancel}>取消</button>}
          <button disabled={action.busy} className="primary"><Save/>保存商品</button></div>
      </form>}
      {action.notice}<div className="list queue">{rows.data?.items.map(option)}</div>
      <Pager offset={offset} more={!!rows.data?.more} move={next}/></section>
      {chosen ? <Knowledge key={chosen} code={chosen} updated={rows.refresh} debug={debug}/> :
        <section className="panel empty">登记商品后可填写第一条知识。</section>}
    </div></>
}
