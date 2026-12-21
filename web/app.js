const $ = s => document.querySelector(s)
const modal = $('dialog'), form = $('form'), day = $('#day')
const esc = s => String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const states = {SCHEDULED:'По расписанию',DELAYED:'Задержан',CANCELLED:'Отменён',DEPARTED:'Вылетел',ARRIVED:'Прибыл'}
const roles = {USER:'Пассажир',ADMIN:'Администратор',OPERATOR:'Оператор'}
const local = t => new Date(+new Date(t)+10800000).toISOString().slice(0,16)
const date = t => local(t).slice(0,10)
const time = t => local(t).slice(11)
const pretty = d => new Date(d+'T12:00').toLocaleDateString('ru',{day:'numeric',month:'short',year:d.slice(0,4)!==date(Date.now()).slice(0,4)?'numeric':undefined})
const plane = angle => '<svg viewBox="0 0 24 24" aria-hidden="true"><path transform="rotate('+angle+' 12 12)" d="M22 12q0-1.6-3-1.6h-5L8 2H5l3 8.4H4L2 8H1l1 4-1 4h1l2-2.4h4L5 22h3l6-8.4h5q3 0 3-1.6"/></svg>'
$('[data-side=out]').insertAdjacentHTML('afterbegin',plane(-22))
$('[data-side=in]').insertAdjacentHTML('afterbegin',plane(22))
function tick(){
  const now=time(Date.now())
  const [hours,minutes]=now.split(':').map(Number)
  $('#clock').textContent=now
  $('#hour').setAttribute('transform','rotate('+(hours*30+minutes/2)+' 30 30)')
  $('#minute').setAttribute('transform','rotate('+minutes*6+' 30 30)')
}
tick()
setInterval(tick,1000)

let user, flights=[], side='all', airports=[], token=sessionStorage.airport
const staff = () => ['OPERATOR','ADMIN'].includes(user?.role)
function session(account){
  user=account
  token=account?.token
  if(token) sessionStorage.airport=token
  else sessionStorage.removeItem('airport')
  $('#account span').textContent=user?'Кабинет':'Войти'
  $('#signup').hidden=!!user
  $('#staff').hidden=!staff()
}
async function api(path,method='GET',body){
  const headers={'Content-Type':'application/json'}
  if(token) headers.Authorization='Bearer '+token
  const response=await fetch('/api/v1/'+path,{method,headers,body:JSON.stringify(body),cache:'no-store'})
  const result=await response.json()
  if(response.ok) return result.data
  if(response.status===401 && path!=='auth/login') session(null)
  const code=result.error?.code
  if(path==='auth/register' && response.status===409)throw Error('Этот логин уже занят. Выберите другой или войдите.')
  if(path==='auth/register' && response.status===400)throw Error('Проверьте логин и пароль.')
  const errors={INVALID_CREDENTIALS:'Проверьте логин и пароль.',ACCOUNT_BLOCKED:'Учётная запись заблокирована.',CONFLICT:'Такая запись уже существует или используется.',EMAIL_UNAVAILABLE:'Не удалось отправить письмо.'}
  throw new Error(errors[code]||({401:'Войдите заново.',403:'Нет доступа.',429:'Повторите попытку через минуту.',404:'Запись не найдена или код устарел.'})[response.status]||'Проверьте введённые данные и повторите попытку.')
}
function message(e){return e instanceof TypeError?'Нет связи с сервером. Попробуйте ещё раз.':e.message}
const eventTime = f => side==='in'?f.arrivalAt:f.departureAt
function dates(prefer=day.value){
  const days=[...new Set(flights.map(f=>date(eventTime(f))))].sort()
  const today=date(Date.now())
  day.replaceChildren(...days.map(d=>new Option((d===today?'Сегодня, ':'')+pretty(d),d)),new Option('Все даты','*'))
  day.value=days.includes(prefer)||prefer==='*'?prefer:days.includes(today)?today:days.at(-1)||'*'
  render()
}
const statusTag = f => '<span class="status '+f.status+'">'+states[f.status]+'</span>'
function render(){
  const q=$('#query').value.toLowerCase().replace(/[-\s]/g,'')
  const filtered=flights.filter(f=>{
    const from=f.departureAirport.city,to=f.arrivalAirport.city
    return (side==='all'||(side==='out'?from:to)==='Минск') &&
      (day.value==='*'||date(eventTime(f))===day.value) &&
      [from,to,f.flightNumber].some(s=>s.toLowerCase().replace(/[-\s]/g,'').includes(q))
  }).sort((a,b)=>new Date(eventTime(a))-new Date(eventTime(b)))
  $('.heading span').textContent=side==='in'?'Прилёт':'Вылет'
  $('#rows').innerHTML=filtered.map(f=>`<button class="row" data-id="${f.id}">
    <span class="time">${time(eventTime(f))}${day.value==='*'?'<br><small>'+pretty(date(eventTime(f)))+'</small>':''}</span>
    <span class="num">${esc(f.flightNumber)}</span><span class="from"><i>Откуда</i>${esc(f.departureAirport.city)}</span><span class="to"><i>Куда</i>${esc(f.arrivalAirport.city)}</span>${statusTag(f)}<span class="more" aria-hidden="true"></span></button>`).join('')||
    '<div class="empty">По этим условиям рейсов нет.<button id="clear">Сбросить фильтры</button></div>'
}
async function load(prefer){
  try{flights=await api('flights');dates(prefer)}
  catch(e){$('#rows').innerHTML='<div class="empty">'+esc(message(e))+'</div>'}
}
$('#tabs').onclick=e=>{
  const b=e.target.closest('button')
  if(!b)return
  side=b.dataset.side
  for(const item of $('#tabs').children)item.setAttribute('aria-pressed',String(item===b))
  dates()
}
$('#query').oninput=render
day.onchange=render
$('#refresh').onclick=()=>load()
$('#rows').onclick=e=>{
  if(e.target.id==='clear'){
    $('#query').value=''
    day.value='*'
    $('[data-side=all]').click()
    return
  }
  const f=flights.find(item=>item.id===e.target.closest('button')?.dataset.id)
  if(f) detail(f)
}

const field=(label,name,type='text',value='',attrs='')=>`<label>${label}<input required name="${name}" type="${type}" value="${esc(value)}" ${attrs}></label>`
const link=(text,id)=>`<button type="button" class="link" id="${id}">${text}</button>`
$('#close').onclick=()=>modal.close()
function show(title,html,submit,action,extra=''){
  form.innerHTML='<h2>'+esc(title)+'</h2>'+html+'<p id="error" role="alert"></p>'+(submit?'<button class="primary">'+submit+'</button>':'')+extra
  form.onsubmit=async e=>{
    e.preventDefault()
    if(!action)return
    const btn=form.querySelector('.primary')
    btn.disabled=true
    try{await action(Object.fromEntries(new FormData(form)))}
    catch(err){if(btn.isConnected)$('#error').textContent=message(err)}
    finally{btn.disabled=false}
  }
  if(!modal.open)modal.showModal()
  form.querySelector('input,select,button')?.focus()
}
const loginField=v=>field('Логин','login','text',v,'autocomplete="username" autocapitalize="none" spellcheck="false" minlength="3" maxlength="32" pattern="[A-Za-z0-9_][A-Za-z0-9_.\\-]{2,31}" placeholder="Например, teacher" title="От 3 до 32 символов. Используйте латиницу, цифры и знак подчёркивания. Точка и дефис допустимы после первого символа."')
const password=(reset=false)=>field('Пароль',reset?'newPassword':'password','password','','minlength="8" maxlength="72"')
const code=field('Код из письма','token','text','','pattern="[A-Fa-f0-9]{64}"')
const fullName=v=>field('Имя','fullName','text',v,'maxlength="120"')
function login(username='',hint=''){
  show('Вход в кабинет',hint+loginField(username)+password(),'Войти',async data=>{
    session(await api('auth/login','POST',data))
    modal.close()
  },link('Зарегистрироваться','register')+link('Забыли пароль?','forgot'))
  $('#register').onclick=()=>register(form.elements.login.value)
  $('#forgot').onclick=()=>show('Восстановление пароля','<small>Код получат только пользователи, которые раньше указали почту.</small>'+loginField(form.elements.login.value),'Получить код',async data=>{
    await api('auth/password/request','POST',data)
    show('Новый пароль',code+password(true),'Сменить пароль',async values=>{
      await api('auth/password/reset','POST',{...data,...values})
      login(data.login,'Пароль изменён.')
    },back)
  },back)
}
const back=link('Вернуться ко входу','back')
form.onclick=e=>{if(e.target.id==='back')login(form.elements.login?.value)}
$('#signup').onclick=()=>register()
function register(username=''){
  const pass=field('Пароль','password','password','','autocomplete="new-password" minlength="8" maxlength="72" placeholder="Не меньше 8 символов"')
  show('Регистрация',loginField(username)+'<small>От 3 до 32 символов. Используйте латинские буквы и цифры.</small>'+pass,'Зарегистрироваться',async data=>{
    const account=await api('auth/register','POST',data)
    session(account)
    $('#account').click()
  },link('Уже есть аккаунт? Войти','back'))
}
$('#account').onclick=()=>{
  if(!user)return login()
  show('Личный кабинет','<p>'+roles[user.role]+'<br>Логин '+esc(user.login)+'</p>'+fullName(user.fullName),'Сохранить',async data=>{
    session({...await api('account','PATCH',data),token})
    modal.close()
  },link('Выйти','logout'))
  $('#logout').onclick=async()=>{
    try{await api('auth/logout','POST');session(null);modal.close()}
    catch(e){$('#error').textContent=message(e)}
  }
}
function detail(f){
  const stop=(name,t,a)=>'<p><b>'+name+' · '+pretty(date(t))+', '+time(t)+'</b><br>'+esc(a.city)+' · '+esc(a.name)+'</p>'
  show('Рейс '+f.flightNumber,statusTag(f)+stop('Вылет',f.departureAt,f.departureAirport)+stop('Прилёт',f.arrivalAt,f.arrivalAirport)+'<small>Время указано по Минску.</small>',staff()?'Редактировать':'Закрыть',()=>staff()?edit(f):modal.close(),staff()?link('Удалить рейс','remove'):'')
  if(staff())$('#remove').onclick=()=>show('Удалить рейс '+f.flightNumber+'?','Рейс исчезнет из расписания.','Удалить',async()=>{
    await api('flights/'+f.id,'DELETE')
    modal.close()
    await load()
  },link('Отмена','cancel'))
}
form.addEventListener('click',e=>{if(e.target.id==='cancel')modal.close()})
function choice(label,name,options,value){
  return `<label>${label}<select required name="${name}">${options.map(([id,text])=>'<option value="'+id+'" '+(value===id?'selected':'')+'>'+esc(text)+'</option>').join('')}</select></label>`
}
async function edit(f={}){
  const list=new Map()
  for(const item of flights) for(const a of [item.departureAirport,item.arrivalAirport])list.set(a.id,a.city+' · '+a.name)
  if(user.role==='ADMIN'){
    airports=await api('airports')
    for(const a of airports)list.set(a.id,a.city+' · '+a.name)
  }
  const stops=[...list]
  show(f.id?'Изменить рейс':'Новый рейс',
    field('Номер рейса','flightNumber','text',f.flightNumber,'maxlength="20"')+
    choice('Откуда','departureAirportId',stops,f.departureAirportId)+choice('Куда','arrivalAirportId',stops,f.arrivalAirportId||stops[1]?.[0])+
    field('Вылет по минскому времени','departureAt','datetime-local',f.id?local(f.departureAt):'')+
    field('Прилёт по минскому времени','arrivalAt','datetime-local',f.id?local(f.arrivalAt):'')+
    choice('Статус','status',Object.entries(states),f.status),'Сохранить',async data=>{
      if(data.departureAirportId===data.arrivalAirportId)throw Error('Выберите разные аэропорты.')
      if(data.departureAt>=data.arrivalAt)throw Error('Прилёт должен быть позже вылета.')
      for(const key of ['departureAt','arrivalAt'])data[key]+=':00+03:00'
      await api(f.id?'flights/'+f.id:'flights',f.id?'PATCH':'POST',data)
      modal.close()
      $('#query').value=''
      $('[data-side=all]').click()
      await load(date(data.departureAt))
    })
}
$('#add').onclick=()=>edit().catch(e=>show('Ошибка',esc(message(e))))
async function init(){
  if(token){
    try{session({...await api('account'),token})}catch{session(null)}
  }
  await load()
}
init()

