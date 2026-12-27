<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import { workspaceAction, type WorkspaceFile, type WorkspaceStatus } from '../workspace'

const props = defineProps<{ kb: string; title: string; selected: string; collapsed: boolean; canEdit: boolean; accept: string }>()
const emit = defineEmits<{
  select:[string]; preview:[string]; upload:[File[]]; collapse:[]; changed:[]; activity:[]; bound:[boolean]
}>()
type Row = { path:string; name:string; folder:string; file?:WorkspaceFile; depth:number; count:number }
const root = ref('')
const files = ref<WorkspaceFile[]>([])
const dirs = ref<string[]>([])
const closed = ref(new Set<string>())
const active = ref('')
const search = ref('')
const issue = ref('')
const busy = ref(false)
const loading = ref(true)
const pending = ref(0)
const last = ref(0)
const maxRows = ref(300)
const width = ref(Number(localStorage.getItem('wk-folder-width')) || 274)
const fileInput = ref<HTMLInputElement>()
const dirInput = ref<HTMLInputElement>()
const menu = ref<{row:Row;x:number;y:number}>()
const drag = ref<Row>()
const over = ref<string>()
const name = ref('')
const dest = ref('')
const modal = ref('')
const errorText = ref('')
const current = ref<Row>()
const confirmInfo = ref<any>()
const input = ref<HTMLInputElement>()
let revision = ''
let timer: number
let subscription: AbortController | undefined
let cursor: string | undefined
let gone = false
let stopDialog: ((ok:boolean)=>void) | undefined
const join = (a:string,b:string)=>a ? a+'/'+b : b
const parent = (p:string)=>p.split('/').slice(0,-1).join('/')
const base = (p:string)=>p.split('/').pop() || ''
const act = <T=any,>(cmd:string, params:object={})=>workspaceAction<T>(props.kb,cmd,params)
const folder = (p:string):Row=>({path:p,name:p?base(p):props.title,folder:parent(p),depth:p?p.split('/').length:0,count:0})
const selected = computed(()=>folder(props.selected))
const status = computed(()=>loading.value?'正在连接':busy.value?'处理中…':issue.value?'同步异常':!root.value?'未启用同步':pending.value?'正在核对文件…':last.value>0?'已同步':'准备同步')
const updated = computed(()=>last.value>0?new Date(last.value*1000).toLocaleString():'尚未同步')
const allowed = (r:Row)=>!!root.value && props.canEdit && (!r.file || r.file.source)
const cn = new Intl.Collator('zh-CN',{numeric:true,sensitivity:'base'})
const structure = computed(()=>{
  const nodes = new Map<string,Row>()
  const children = new Map<string,Row[]>()
  function attach(row:Row){
    const siblings = children.get(row.folder) || []
    siblings.push(row)
    children.set(row.folder,siblings)
  }
  function ensure(p:string):Row{
    let r=nodes.get(p)
    if(!r){
      r=folder(p)
      nodes.set(p,r)
      if(p){ensure(r.folder);attach(r)}
    }
    return r
  }
  ensure('')
  dirs.value.forEach(ensure)
  for(const f of files.value){
    let r=ensure(f.folder)
    attach({path:join(f.folder,f.name),name:f.name,folder:f.folder,file:f,depth:r.depth+1,count:0})
    for(;;){
      r.count++
      if(!r.path) break
      r=ensure(r.folder)
    }
  }
  for(const list of children.values()) list.sort((a,b)=>Number(!!a.file)-Number(!!b.file)||cn.compare(a.name,b.name))
  return {nodes,children}
})
const rows = computed(()=>{
  const {nodes,children}=structure.value
  const q=search.value.trim().toLocaleLowerCase()
  const list:Row[]=[]
  function walk(row:Row){
    if(q && row.path && !row.path.toLocaleLowerCase().includes(q)){
      if(row.file)return
      const pos=list.length
      for(const child of children.get(row.path)||[]) walk(child)
      if(list.length>pos)list.splice(pos,0,row)
      return
    }
    list.push(row)
    if(!row.file && (q || !closed.value.has(row.path)))for(const child of children.get(row.path)||[]) walk(child)
  }
  walk(nodes.get('')!)
  return list
})
const destinations = computed(()=>[...structure.value.nodes.keys()].filter(p=>{
  const r=current.value
  return !r || r.file || (p!==r.path && !p.startsWith(r.path+'/'))
}).sort(cn.compare))
const icons:Record<string,string>={pdf:'pdf',doc:'word',docx:'word',docm:'word',odt:'word',rtf:'word',wps:'word',xls:'excel',xlsx:'excel',xlsm:'excel',xlsb:'excel',xltx:'excel',ods:'excel',et:'excel',csv:'excel',ppt:'powerpoint',pptx:'powerpoint',pptm:'powerpoint',odp:'powerpoint',dps:'powerpoint',md:'markdown',jpg:'image',png:'image',json:'json'}
const fileIcon=(r:Row)=>icons[r.name.split('.').pop()?.toLowerCase()||'']||'txt'
const toggle=(p:string)=>{if(closed.value.has(p))closed.value.delete(p);else closed.value.add(p)}
function expand(p:string){
  closed.value.delete('')
  while(p){closed.value.delete(p);p=parent(p)}
}
watch(()=>props.selected,p=>{expand(p);active.value=''})
watch(search,()=>{maxRows.value=300})
function click(r:Row){
  if(r.file){active.value=r.file.id;emit('preview',r.file.id);return}
  active.value=''
  if(props.selected===r.path)toggle(r.path)
  else{expand(r.path);emit('select',r.path)}
}
async function refresh(wait=false){
  if(gone)return
  clearTimeout(timer)
  subscription?.abort()
  const controller=new AbortController()
  subscription=controller
  let retry=3500
  try{
    const t=await workspaceAction<WorkspaceStatus>(props.kb,'status',
      {revision,cursor:wait?cursor:undefined},controller.signal)
    if(controller.signal.aborted)return
    const activity=cursor!==undefined && cursor!==t.cursor
    cursor=t.cursor
    // The server holds the next request until a change or a reconciliation
    // heartbeat. Older servers without a cursor retain timed refreshes.
    if(cursor!==undefined)retry=0
    root.value=t.root
    issue.value=t.issue
    last.value=t.last
    pending.value=t.pending
    emit('bound',!!t.root)
    if(t.revision!==revision){
      files.value=t.files||[]
      dirs.value=t.dirs||[]
      const changed=!!revision
      revision=t.revision
      if(changed) emit('changed')
    }else if(activity)emit('activity')
  }catch(e:any){
    if(!controller.signal.aborted)issue.value=e?.message||'暂时无法连接本地服务'
  }finally{
    if(!controller.signal.aborted){
      loading.value=false
      if(!document.hidden&&!gone)timer=window.setTimeout(()=>void refresh(true),retry)
    }
  }
}
function visibilityChanged(){
  if(document.hidden){
    clearTimeout(timer)
    subscription?.abort()
  }else void refresh()
}
function dismiss(){menu.value=undefined}
function escape(e:KeyboardEvent){if(e.key==='Escape')dismiss()}
onMounted(()=>{
  void refresh()
  document.addEventListener('visibilitychange',visibilityChanged)
  document.addEventListener('pointerdown',dismiss)
  document.addEventListener('keydown',escape)
  window.addEventListener('resize',dismiss)
})
onBeforeUnmount(()=>{
  gone=true;clearTimeout(timer);subscription?.abort();stopDialog?.(false)
  document.removeEventListener('visibilitychange',visibilityChanged)
  document.removeEventListener('pointerdown',dismiss)
  document.removeEventListener('keydown',escape)
  window.removeEventListener('resize',dismiss)
})
function showMenu(e:MouseEvent,row:Row){
  e.preventDefault()
  if(!allowed(row))return
  menu.value={row,x:Math.min(e.clientX,innerWidth-190),y:Math.max(6,Math.min(e.clientY,innerHeight-302))}
}
function show(kind:string,row:Row=selected.value){
  dismiss()
  if(busy.value)return
  current.value=row
  name.value=kind==='rename'?row.name:''
  dest.value=row.folder
  modal.value=kind;errorText.value=''
  nextTick(()=>{input.value?.focus();input.value?.select()})
}
function close(ok=false){
  modal.value='';errorText.value=''
  stopDialog?.(ok);stopDialog=undefined
}
function choose(r:Row,dir:boolean){
  dismiss();expand(r.path);emit('select',r.path)
  const picker=dir?dirInput.value:fileInput.value
  if(picker){picker.value='';picker.click()}
}
function upload(e:Event){
  const list=Array.from((e.target as HTMLInputElement).files||[]).filter(f=>!f.name.startsWith('~$')&&!f.name.startsWith('.'))
  if(list.length)emit('upload',list)
}
async function run(fn:()=>Promise<void>){
  if(busy.value)return
  busy.value=true;errorText.value=''
  try{await fn()}
  catch(e:any){
    const msg=e?.message||'操作失败，请刷新后重试'
    if(modal.value)errorText.value=msg
    else MessagePlugin.error(msg)
  }finally{busy.value=false;if(!gone)await refresh()}
}
function sync(){
  run(async()=>{await act('sync');MessagePlugin.success('已核对本地目录，新增及修改的文档将继续解析')})
}
function open(p:string){
  dismiss()
  run(async()=>{await act('open',{path:p})})
}
async function move(r:Row,target:string){
  if(r.path===target)return
  await act('move',{path:r.path,target,ids:r.file?[r.file.id]:[]})
  expand(parent(target))
  if(!r.file && (props.selected===r.path||props.selected.startsWith(r.path+'/')))emit('select',target+props.selected.slice(r.path.length))
  MessagePlugin.success('已更新本地目录')
}
function draggable(r:Row){return !!r.path && allowed(r) && !busy.value}
function start(e:DragEvent,r:Row){
  if(!draggable(r)||!e.dataTransfer){e.preventDefault();return}
  drag.value=r;e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',r.path)
}
function canDrop(r:Row){
  const d=drag.value
  return d && !r.file && d.folder!==r.path && d.path!==r.path && !r.path.startsWith(d.path+'/')
}
function enter(e:DragEvent,r:Row){
  over.value=undefined
  if(!canDrop(r))return
  e.preventDefault();over.value=r.path
  if(e.dataTransfer)e.dataTransfer.dropEffect='move'
}
function end(){drag.value=undefined;over.value=undefined}
function drop(r:Row){
  const d=drag.value
  if(d&&canDrop(r)) run(()=>move(d,join(r.path,d.name)))
  end()
}
async function askDelete(ids:string[],r?:Row){
  await refresh()
  const sourceIds=new Set(files.value.filter(f=>f.source).map(f=>f.id))
  if(!root.value || (ids.length&&!ids.some(id=>sourceIds.has(id))))return 'standard'
  if(ids.some(id=>!sourceIds.has(id))) throw new Error('请分开删除本地文件和在线文档')
  const data={ids,path:r?.path||''}
  const info=await act('inspect',data)
  if(gone)return 'cancelled'
  confirmInfo.value={...info,data}
  show('recycle',r)
  return new Promise<string>(resolve=>{stopDialog=ok=>resolve(ok?'done':'cancelled')})
}
function remove(r:Row){
  dismiss()
  askDelete(r.file?[r.file.id]:[],r).catch(e=>MessagePlugin.error(e.message))
}
defineExpose({askDelete,refresh})
const titleMap:Record<string,string>={mkdir:'新建文件夹',rename:'重命名',move:'移动到',settings:'本地文件夹同步',recycle:'移入 Windows 回收站',pick:'选择本地文件夹',enable:'启用本地文件夹同步'}
function submit(){
  const r=current.value!
  const kind=modal.value
  run(async()=>{
    if(kind==='recycle'){
      await act('recycle',{...confirmInfo.value.data,token:confirmInfo.value.token})
      MessagePlugin.success('已移入 Windows 回收站')
    }else if(kind==='enable'||kind==='pick'){
      await act(kind)
      MessagePlugin.success('已关联本地文件夹')
    }else if(kind==='move'){
      await move(r,join(dest.value,r.name))
    }else{
      const value=name.value.trim()
      if(!value||/[\\/:*?"<>|]/.test(value)||value.startsWith('.')||value.endsWith('.')) throw new Error('请输入有效的 Windows 文件或文件夹名称')
      if(kind==='mkdir'){
        const p=join(r.path,value)
        await act('mkdir',{path:p})
        expand(p)
        search.value=''
        emit('select',p)
      }else await move(r,join(r.folder,value))
    }
    close(true)
  })
}
function resize(e:PointerEvent){
  const handle=e.currentTarget as HTMLElement
  handle.setPointerCapture(e.pointerId)
  const x=e.clientX,w=width.value
  handle.onpointermove=ev=>{width.value=Math.round(Math.max(210,Math.min(560,w+ev.clientX-x)))}
  handle.onlostpointercapture=()=>{handle.onpointermove=null;localStorage.setItem('wk-folder-width',String(width.value))}
}
</script>

<template>
  <aside v-show="!collapsed" class="wk-tree" aria-label="文件树" :style="{width:width+'px'}">
    <header>
      <strong>文件树</strong>
      <button title="新建文件夹" v-if="root && canEdit" @click="show('mkdir')"><t-icon name="folder-add" /></button>
      <button title="按文件夹导入" v-if="canEdit" @click="choose(selected,true)"><t-icon name="folder-import" /></button>
      <button title="全部展开或折叠" @click="closed.size ? closed.clear() : closed=new Set([...structure.nodes.keys()].filter(Boolean))"><t-icon name="expand-vertical" /></button>
      <button title="收起文件树" @click="emit('collapse')"><t-icon name="chevron-left-double" /></button>
    </header>
    <div class="wk-find">
      <t-icon name="search" size="15px" />
      <input v-model="search" placeholder="查找文件或文件夹" aria-label="查找文件或文件夹" @keydown.esc="search=''">
      <button v-if="search" @click="search=''" title="清除"><t-icon name="close" /></button>
    </div>
    <input hidden type="file" multiple ref="fileInput" :accept="accept" @change="upload">
    <input hidden type="file" multiple webkitdirectory ref="dirInput" @change="upload">
    <section class="wk-items" role="tree" @scroll="dismiss">
      <div v-for="r in rows.slice(0,maxRows)" :key="r.file?'f'+r.file.id:'d'+r.path"
        class="wk-row" tabindex="0" role="treeitem" :data-path="r.path" :data-kind="r.file?'file':'folder'"
        :style="{paddingLeft:Math.min(132,4+15*r.depth)+'px'}"
        :aria-expanded="r.file?undefined:!closed.has(r.path)"
        :class="{chosen:r.file?r.file.id===active:!active&&selected.path===r.path,drop:over===r.path}"
        :title="r.path||title" :draggable="draggable(r)"
        @dragstart.stop="start($event,r)" @dragover.stop="enter($event,r)" @drop.stop.prevent="drop(r)" @dragend.stop="end"
        @keydown.enter.self.prevent="click(r)" @keydown.f2.self.prevent="draggable(r)&&show('rename',r)"
        @keydown.delete.self.prevent="draggable(r)&&remove(r)" @click="click(r)" @contextmenu.stop="showMenu($event,r)">
        <template v-if="!r.file">
          <button :title="closed.has(r.path)?'展开':'折叠'" @click.stop="toggle(r.path)" class="wk-chevron">
            <t-icon :name="closed.has(r.path)&&!search?'chevron-right':'chevron-down'" size="14px" />
          </button>
          <t-icon :name="closed.has(r.path)&&!search?'folder':'folder-open'" class="wk-folder" size="17px" />
        </template>
        <t-icon v-else :name="'file-'+fileIcon(r)" :class="['wk-file',fileIcon(r)]" size="17px" />
        <span class="wk-label">{{ r.name }}</span>
        <span v-if="!r.file" class="wk-count">{{ r.count }}</span>
        <span v-else-if="r.file.status!=='completed'" class="wk-dot" :class="{fail:r.file.status==='failed'}" :title="r.file.status==='failed'?'解析失败':'处理状态 · '+r.file.status"></span>
        <button v-if="allowed(r)" class="wk-more" title="更多操作" @click.stop="showMenu($event,r)"><t-icon name="more" /></button>
      </div>
      <button v-if="maxRows<rows.length" class="wk-next" @click="maxRows+=300">加载更多（剩余 {{rows.length-maxRows}} 项）</button>
      <div v-else-if="!loading && !busy && rows.length===1 && (search||(!dirs.length&&!files.length))" class="wk-empty">
        <template v-if="search">没有匹配的文件或文件夹</template>
        <template v-else>
          <t-icon name="folder-open" size="28px" />
          <span>此知识库还没有文件</span>
          <button v-if="canEdit" @click="choose(selected,false)">导入文件</button>
        </template>
      </div>
    </section>
    <footer>
      <button class="wk-sync" @click="show('settings')" :title="issue || root || '设置同步目录'">
        <i :class="{warning:issue,off:!root}"></i>{{ status }}<t-icon name="chevron-down" size="13px"/>
      </button>
      <button v-if="root" title="打开同步目录" @click="open('')"><t-icon name="folder-open" /></button>
      <button v-if="root" title="立即同步" :disabled="busy" @click="sync"><t-icon name="refresh" /></button>
      <button title="同步设置" @click="show('settings')"><t-icon name="setting" /></button>
    </footer>
    <div class="wk-resize" role="separator" aria-label="调整文件树宽度" @pointerdown.prevent="resize"></div>
  </aside>
  <Teleport to="body">
    <div v-if="menu" class="wk-popup" :style="{left:menu.x+'px',top:menu.y+'px'}" @pointerdown.stop @contextmenu.prevent>
      <template v-if="!menu.row.file">
        <button @click="show('mkdir',menu.row)"><t-icon name="folder-add"/>新建文件夹</button>
        <button @click="choose(menu.row,false)"><t-icon name="file-add"/>导入文件</button>
        <button @click="choose(menu.row,true)"><t-icon name="folder-import"/>按文件夹导入</button>
        <button @click="open(menu.row.path)"><t-icon name="folder-open"/>在资源管理器打开</button>
      </template>
      <template v-if="menu.row.path">
        <button @click="show('rename',menu.row)"><t-icon name="edit"/>重命名</button>
        <button @click="show('move',menu.row)"><t-icon name="folder-move"/>移动到…</button>
        <button class="wk-delete" @click="remove(menu.row)"><t-icon name="delete"/>移入回收站</button>
      </template>
      <button v-else @click="show('settings')"><t-icon name="setting"/>同步设置</button>
    </div>
  </Teleport>
  <t-dialog :visible="!!modal" :header="titleMap[modal]" :footer="false" width="428px"
    :close-on-overlay-click="false" :close-on-esc-keydown="!busy" :close-btn="!busy" @close="!busy && close()">
    <div v-if="modal" class="wk-dialog">
      <template v-if="modal==='settings'">
        <p v-if="root" class="wk-path">{{root}}</p>
        <p v-if="root">上次同步 {{updated}}。本地修改会更新索引，在文件树里移动或删除也会影响磁盘原件。</p>
        <p v-else>当前文档库尚未绑定目录。启用后将导出已有文件，并自动同步本地新增和修改的文档。</p>
        <p v-if="issue" class="wk-error">{{issue}}</p>
        <div class="wk-actions">
          <t-button variant="outline" @click="show('pick')">{{root?'更换目录':'选择已有目录'}}</t-button>
          <t-button v-if="!root" @click="show('enable')">使用包内目录</t-button>
          <t-button v-else @click="close();sync()">立即同步</t-button>
        </div>
      </template>
      <template v-else>
        <template v-if="modal==='recycle'">
          <p>确认将 <b>{{confirmInfo.data.ids.length>1?'选中的文件':confirmInfo.name}}</b> 移入 Windows 回收站？</p>
          <p>共 {{confirmInfo.count}} 个文件<span v-if="confirmInfo.folders">、{{confirmInfo.folders}} 个文件夹（含所选文件夹）</span>。对应的知识库索引也会移除。</p>
          <p v-if="confirmInfo.extra>0" class="wk-error">还包含 {{confirmInfo.extra}} 个未入库的文件，它们也会被移入回收站。</p>
        </template>
        <template v-else-if="modal==='pick'||modal==='enable'">
          <p>{{modal==='pick'?'接下来将在 Windows 中选择文件夹。所选目录下支持的文档会自动导入此知识库。':'将在便携包 data\workspace 下建立专属目录。'}}</p>
          <p>库内现有文件会复制到新目录。遇到同名不同内容的文件会停止，不会覆盖。{{root?'旧目录中的文件将保留，停止同步。':''}}</p>
        </template>
        <template v-else>
          <p class="wk-path">{{ current?.path || title }}</p>
          <select v-if="modal==='move'" v-model="dest" aria-label="移动目标">
            <option v-for="p in destinations" :key="p" :value="p">{{p||title+'（根目录）'}}</option>
          </select>
          <input v-else ref="input" v-model="name" :placeholder="modal==='mkdir'?'输入文件夹名称':'输入新名称'" @keyup.enter="submit" />
        </template>
        <p v-if="errorText" class="wk-error">{{errorText}}</p>
        <div class="wk-actions">
          <t-button variant="outline" :disabled="busy" @click="close()">取消</t-button>
          <t-button :theme="modal==='recycle'?'danger':'primary'" :loading="busy" @click="submit">
            {{modal==='recycle'?'移入回收站':modal==='pick'?'选择文件夹':modal==='mkdir'?'新建':'确定'}}
          </t-button>
        </div>
      </template>
    </div>
  </t-dialog>
</template>

<style scoped lang="less">
.wk-tree {
  flex:0 0 auto; display:flex; flex-direction:column; position:relative; min-height:0;
  box-sizing:border-box; max-width:46%; padding-right:14px; margin-right:18px;
  border-right:1px solid var(--td-component-stroke);
  font-size:13px; color:var(--td-text-color-primary);
  header,footer,.wk-find,.wk-row {display:flex; align-items:center; gap:5px;flex-shrink:0}
  header {height:32px; margin-bottom:10px}
  header strong {font-size:14px; font-weight:600; flex:1; white-space:nowrap}
  footer {border-top:1px solid var(--td-component-stroke);padding-top:10px;margin-top:6px}
  .wk-sync{font-size:12px;width:auto;max-width:100%;margin-right:auto;gap:7px;padding:0 5px}
  .wk-sync i {width:7px;height:7px;background:var(--td-success-color);border-radius:50%}
  .wk-sync i.off{background:var(--td-text-color-disabled)}
  .wk-sync i.warning{background:var(--td-warning-color)}
  button {border:0;background:transparent;color:var(--td-text-color-secondary);display:inline-flex;align-items:center;justify-content:center;
    flex-shrink:0;cursor:pointer;height:26px;width:25px;border-radius:5px;padding:0;font-size:16px}
  button:hover,.wk-row:hover {background:var(--td-bg-color-container-hover)}
  button:hover{color:var(--td-brand-color)}
  .wk-find {padding:0 9px;height:32px;border-radius:7px;background:var(--td-bg-color-secondarycontainer);
    border:1px solid transparent;color:var(--td-text-color-placeholder);margin-bottom:10px}
  .wk-find:focus-within{border-color:var(--td-brand-color)}
  .wk-find input{border:0;outline:0;flex:1;background:none;color:var(--td-text-color-primary);min-width:0;font:inherit}
  .wk-items{overflow:auto;min-height:0;flex:1;scrollbar-width:thin}
  .wk-row {height:33px;gap:6px;user-select:none;cursor:pointer;box-sizing:border-box;border-radius:6px;padding-right:6px}
  .wk-row:focus-visible,.wk-row.drop {outline:1px solid var(--td-brand-color);outline-offset:-1px}
  .wk-row.chosen,.wk-row.drop {background:var(--app-selection-bg);color:var(--td-brand-color);font-weight:500}
  .wk-label{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .wk-count{font-size:11px;color:var(--td-text-color-placeholder);padding-right:3px}
  .wk-folder{color:var(--td-brand-color);flex-shrink:0}
  .wk-chevron{width:16px;height:22px;color:var(--td-text-color-secondary)}
  .wk-file{margin-left:22px;flex-shrink:0;color:var(--td-text-color-secondary)}
  .wk-file.pdf{color:#d9665e}.wk-file.word{color:#4d86d8}.wk-file.excel{color:#21976c}.wk-file.powerpoint{color:#dc7548}
  .wk-dot{width:6px;height:6px;border-radius:50%;background:var(--td-warning-color)}
  .wk-dot.fail{background:var(--td-error-color)}
  .wk-more{display:none;height:22px;width:22px}
  .wk-row:hover,.wk-row:focus-within{.wk-more{display:flex}.wk-count{display:none}}
  .wk-empty{display:flex;flex-direction:column;align-items:center;gap:10px;padding:30px 6px;color:var(--td-text-color-placeholder)}
  .wk-empty button,.wk-next{color:var(--td-brand-color);font-size:13px;width:auto;padding:0 8px}
  .wk-resize {position:absolute;right:-4px;top:0;bottom:0;width:7px;cursor:col-resize;touch-action:none}
  .wk-resize:hover {background:var(--app-selection-bg)}
}
.wk-popup{
  position:fixed;z-index:3000;width:182px;padding:5px;box-sizing:border-box;border:1px solid var(--td-component-stroke);
  border-radius:9px;background:var(--td-bg-color-container);box-shadow:var(--td-shadow-2);
  button{border:none;background:transparent;display:flex;align-items:center;gap:10px;height:33px;font-size:13px;
    padding:0 10px;color:var(--td-text-color-primary);width:100%;cursor:pointer;border-radius:5px}
  button:hover{background:var(--td-bg-color-container-hover)}
  .wk-delete{color:var(--td-error-color)}
}
.wk-dialog {
  p {margin:0 0 12px;overflow-wrap:anywhere;line-height:1.65}
  .wk-path{font-size:13px;background:var(--td-bg-color-secondarycontainer);padding:8px;border-radius:5px;white-space:pre-wrap}
  .wk-error{color:var(--td-error-color);margin-top:10px}
  input,select {box-sizing:border-box;width:100%;padding:7px 10px;border:1px solid var(--td-component-stroke);border-radius:5px;
    font:inherit;outline-color:var(--td-brand-color);color:var(--td-text-color-primary);background:var(--td-bg-color-container)}
  .wk-actions {display:flex;justify-content:flex-end;gap:10px;margin-top:22px}
}
@media(max-width:1000px){.wk-tree{width:100%!important;max-width:100%;height:clamp(190px,34vh,310px);padding:0 0 10px;
 margin:0 0 12px;border-right:0;border-bottom:1px solid var(--td-component-stroke);.wk-resize{display:none}}}
</style>
