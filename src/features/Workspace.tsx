import { useEffect, useId, useMemo, useRef, useState, lazy, Suspense } from 'react'
import { Activity, ArrowDownToLine, ArrowRight, Check, CircleHelp, CloudDownload, CloudSun, FileText, FlaskConical, LoaderCircle, MapPin, Plus, RefreshCw, Satellite, Send, ShieldCheck, Sparkles, Sprout, Upload, Wheat } from 'lucide-react'
import { jsonSafe, post, request } from '../api/client'
import type { ApiRecord, Farm } from '../types'
import './workspace.css'

const MapPicker = lazy(() => import('./MapPicker'))
const ResultChart = lazy(() => import('./ResultChart'))
type PageId = 'overview'|'farms'|'crops'|'soil'|'climate'|'disease'|'market'|'geospatial'|'twin'|'optimization'|'sustainability'|'copilot'|'reports'|'health'
type WorkspaceProps = { page: string; farms: Farm[]; farm: Farm|null; language: 'en'|'hi'; records: ApiRecord[]; onRecord: (record: ApiRecord)=>void; onFarmCreated: (id?:string)=>void }
type Values = Record<string, string | boolean>
type DistrictCoverage = { state: string; district: string; crops: { name: string; seasons: string[] }[] }
type Coverage = { districts: DistrictCoverage[]; soil_threshold_states: string[] }
type RegionalFormProps = { farm: Farm|null; values: Values; set: (key:string,value:string|boolean)=>void; run: RunRequest; busy: boolean; coverage: Coverage|null }
type RunRequest = <T=unknown>(path:string,payload?:unknown,method?:'GET'|'POST'|'PUT'|'UPLOAD',label?:string)=>Promise<T|undefined>

const descriptions: Record<PageId, [string,string]> = {
  overview: ['Good morning, farmer', 'A clear view of the information available for your farm.'],
  farms: ['Your farms', 'Keep farm location and field details together in one place.'],
  crops: ['Regional crop intelligence', 'Compare crop suitability using the regional evidence available in the service.'],
  soil: ['Soil health laboratory', 'Enter lab measurements to receive a sourced screening assessment.'],
  climate: ['Climate monitor', 'Review attributed weather information and explainable screening indicators.'],
  disease: ['Crop health scanner', 'Upload a clear plant image for cautious, evidence-based symptom screening.'],
  market: ['Market intelligence', 'Look up reported mandi prices and compare transparent farm economics.'],
  geospatial: ['Satellite field monitor', 'Discover and analyze real Sentinel-2 observations for a farm boundary.'],
  twin: ['Farm digital twin', 'Explore what-if scenarios using explicit assumptions and actual service calculations.'],
  optimization: ['Crop optimization', 'Rank eligible alternatives against your selected farming priorities.'],
  sustainability: ['EcoScore & sustainability', 'Review a custom screening score only when its data is sufficient.'],
  copilot: ['Agricultural copilot', 'Ask a question, review the tools used, and inspect the evidence behind the answer.'],
  reports: ['Farm assessment reports', 'Download a dated PDF assembled from validated results in this browser session.'],
  health: ['System health', 'Check local API readiness and which optional intelligence providers are configured.'],
}
const hindiTitles: Partial<Record<PageId, string>> = {
  overview:'अवलोकन',farms:'खेत प्रबंधन',crops:'क्षेत्रीय फसल जानकारी',soil:'मृदा स्वास्थ्य प्रयोगशाला',
  climate:'जलवायु निगरानी',disease:'फसल स्वास्थ्य जांच',market:'कृषि बाजार जानकारी',
  geospatial:'उपग्रह खेत निगरानी',twin:'खेत डिजिटल ट्विन',optimization:'फसल अनुकूलन',
  sustainability:'इकोस्कोर और स्थिरता',copilot:'कृषि सहायक',reports:'खेत मूल्यांकन रिपोर्ट',health:'सिस्टम स्थिति',
}

const cropNames = ['Rice','Wheat','Maize','Potato','Tomato','Sugarcane','Cotton','Mustard','Groundnut','Soybean','Chickpea','Millets']
const seasons = ['Kharif','Rabi','Zaid']
const sameRegionName = (left: string, right: string) => left.trim().toLowerCase() === right.trim().toLowerCase()
const districtCoverage = (coverage: Coverage|null, state: string, district: string) => coverage?.districts.find(entry => sameRegionName(entry.state,state) && sameRegionName(entry.district,district))
const regionalStates = (coverage: Coverage|null) => [...new Set(coverage?.districts.map(entry => entry.state))].sort()
const regionalDistricts = (coverage: Coverage|null, state: string) => coverage?.districts.filter(entry => sameRegionName(entry.state,state)).map(entry => entry.district).sort() ?? []
const number = (value: string|boolean|undefined, fallback=0):number => value === '' || value === undefined ? fallback : Number(value)
const optionalNumber = (value: string|boolean|undefined) => value === '' || value === undefined ? undefined : Number(value)
const isoDate = (daysAgo = 0) => { const day = new Date(); day.setDate(day.getDate()-daysAgo); return day.toISOString().slice(0,10) }

function Field({ label, value, onChange, type='text', placeholder, required=false, options, suggestions, min, max, step, hint, disabled=false }: {
  label:string; value:string|boolean; onChange:(v:string|boolean)=>void; type?:string; placeholder?:string; required?:boolean; suggestions?:string[];
  options?:string[]; min?:number|string; max?:number|string; step?:number|string; hint?:string; disabled?:boolean
}) {
  const suggestionId = useId()
  return <label className="field"><span>{label}{required&&<i> *</i>}</span>{options ? <select required={required} value={String(value)} onChange={e=>onChange(e.target.value)} disabled={disabled}>
    {options.map(option=><option key={option} value={option}>{option || 'Select'}</option>)}
  </select> : type==='checkbox' ? <span className="checkbox-field"><input type="checkbox" checked={Boolean(value)} onChange={e=>onChange(e.target.checked)} disabled={disabled}/>{hint}</span> : type==='textarea' ? <textarea value={String(value)} placeholder={placeholder} required={required} onChange={e=>onChange(e.target.value)} rows={4} disabled={disabled}/> : <input type={type} value={String(value)} placeholder={placeholder} required={required} min={min} max={max} step={step} onChange={e=>onChange(e.target.value)} disabled={disabled} list={suggestions?.length ? suggestionId : undefined}/>}{suggestions?.length ? <datalist id={suggestionId}>{suggestions.map(suggestion=><option key={suggestion} value={suggestion}/>)}</datalist> : null}{hint && type!=='checkbox'&&<small>{hint}</small>}</label>
}

function PageHeader({ page, language }: {page:PageId;language:'en'|'hi'}) {
  const [title,description]=descriptions[page]
  return <div className="page-heading"><div><div className="eyebrow">{page==='overview'?'FARM OVERVIEW':'AGRICULTURAL INTELLIGENCE'}</div><h1>{language==='hi' ? hindiTitles[page]||title : title}</h1><p>{description}</p></div>{page!=='overview'&&<span className="screening-tag"><ShieldCheck size={14}/>{language==='hi'?'साक्ष्य-आधारित जांच':'Evidence-led screening'}</span>}</div>
}

function JsonPanel({ value, error }: {value:unknown;error:string}) {
  if(error) return <div className="notice notice-error" role="alert"><CircleHelp size={17}/><span>{error}</span></div>
  if(value===null) return null
  return <section className="result-panel" aria-live="polite"><div className="result-title"><div><span className="status-check"><Check size={14}/></span><strong>Service response</strong></div><span className="actual-label">VALIDATED API RESULT</span></div><MarketFreshness value={value}/><Suspense fallback={<div className="loading-page"><span className="spinner"/>Preparing chart…</div>}><ResultChart value={value}/></Suspense><OverlayPreview value={value}/><JsonValue value={value}/></section>
}

function MarketFreshness({value}:{value:unknown}) {
  if (!value || typeof value !== 'object' || !('freshness_as_of_ist' in value)) return null
  const page=value as {freshness_as_of_ist:string;historical_records:number;reported_today_records:number;future_dated_records:number}
  const summary=[`${page.reported_today_records} dated today`,`${page.historical_records} historical`]
  if(page.future_dated_records)summary.push(`${page.future_dated_records} future-dated`)
  return <div className="notice notice-info"><span>{summary.join(' · ')} on this page as of {page.freshness_as_of_ist} IST. Freshness follows the arrival date.</span></div>
}

function OverlayPreview({value}:{value:unknown}) {
  if(!value||typeof value!=='object')return null
  const root=value as Record<string,unknown>;const analysis=(root.result&&typeof root.result==='object'?root.result:root) as Record<string,unknown>;
  const overlay=analysis.overlay as {png_base64?:string;index?:string;grid?:{crs?:string;bounds?:number[]}}|undefined
  if(!overlay?.png_base64)return null
  return <div className="overlay-preview"><div className="chart-caption"><strong>Backend-calculated {overlay.index||'vegetation'} overlay</strong><span>Observed raster result · not a basemap</span></div><img src={`data:image/png;base64,${overlay.png_base64}`} alt={`${overlay.index||'Vegetation index'} overlay calculated from the selected satellite scene`}/><small>Grid CRS: {overlay.grid?.crs||'not reported'} · Bounds: {overlay.grid?.bounds?.join(', ')||'not reported'}</small><a className="text-button" download={`ecoreason-${String(overlay.index||'index').toLowerCase()}-overlay.png`} href={`data:image/png;base64,${overlay.png_base64}`}>Download georeferenced overlay PNG</a></div>
}

function JsonValue({value,level=0}:{value:unknown;level?:number}) {
  if(value===null||value===undefined) return <span className="muted">Not reported</span>
  if(typeof value==='string'||typeof value==='number'||typeof value==='boolean') return <span>{String(value)}</span>
  if(Array.isArray(value)) return value.length ? <ul className="result-list">{value.map((item,index)=><li key={index}><JsonValue value={item} level={level+1}/></li>)}</ul> : <span className="muted">None reported</span>
  if(typeof value==='object') {
    const entries=Object.entries(value as Record<string,unknown>).filter(([key,v])=>v!==undefined&&!['png_base64','masks','valid_base64','invalid_base64'].includes(key))
    return <div className={`result-grid ${level>0?'nested':''}`}>{entries.map(([key,item])=><div className="result-item" key={key}><span className="result-key">{key.replaceAll('_',' ')}</span><div className="result-value"><JsonValue value={item} level={level+1}/></div></div>)}</div>
  }
  return null
}

function Metric({label,value,note}:{label:string;value:React.ReactNode;note?:string}) { return <div className="metric-card"><span>{label}</span><strong>{value}</strong>{note&&<small>{note}</small>}</div> }

export default function Workspace({page,farms,farm,language,records,onRecord,onFarmCreated}:WorkspaceProps) {
  const currentPage = (page in descriptions ? page : 'overview') as PageId
  const [result,setResult]=useState<unknown>(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const requestController=useRef<AbortController|null>(null)
  const [values,setValues]=useState<Values>({})
  const [coverage,setCoverage]=useState<Coverage|null>(null)
  useEffect(()=>{
    let active=true
    request<Coverage>('/api/v1/crops/coverage').then(data=>{
      if(active&&Array.isArray(data.districts)&&Array.isArray(data.soil_threshold_states))setCoverage(data)
    }).catch(()=>{})
    return ()=>{active=false}
  },[])
  const [farmsPage,setFarmsPage]=useState<Farm[]>(farms)
  useEffect(()=>{setResult(null);setError('');setBusy(false);setValues({});return()=>requestController.current?.abort()},[page])
  useEffect(()=>{setFarmsPage(farms)},[farms])
  const set=(key:string,value:string|boolean)=>setValues(prev=>({...prev,[key]:value}))
  const run=async<T,>(path:string,payload?:unknown,method:'GET'|'POST'|'PUT'|'UPLOAD'='POST',label:string=currentPage):Promise<T|undefined>=>{
    requestController.current?.abort()
    const controller=new AbortController()
    requestController.current=controller
    setBusy(true);setError('');setResult(null)
    try {
      const data=method==='GET'?await request<T>(path,{signal:controller.signal}):method==='PUT'?await request<T>(path,{method:'PUT',body:JSON.stringify(payload),signal:controller.signal}):method==='UPLOAD'?await request<T>(path,{method:'POST',body:payload as FormData,signal:controller.signal}):await post<T>(path,payload,controller.signal)
      setResult(data)
      onRecord({id:crypto.randomUUID(),label,endpoint:path,createdAt:new Date().toISOString(),data:jsonSafe(data)})
      return data
    } catch(e) { setError(e instanceof Error?e.message:'Unexpected service error.');return undefined }
    finally {if(requestController.current===controller)requestController.current=null;setBusy(false)}
  }
  const selectedFarm = farm
  const farmRequired = !selectedFarm && !['overview','farms','health','reports'].includes(currentPage)
  const header=<PageHeader page={currentPage} language={language}/>
  if(currentPage==='overview') return <><PageHeader page="overview" language={language}/><Overview farms={farms} records={records} onNavigate={(id)=>{location.hash=`/${id}`}} onRefresh={()=>void request<{items:Farm[]}>('/api/v1/farms?limit=100').then(result=>setFarmsPage(result.items)).catch(e=>setError(e instanceof Error?e.message:'Farm list is unavailable.'))}/></>
  if(currentPage==='farms') return <><PageHeader page="farms" language={language}/><FarmManagement farms={farmsPage} coverage={coverage} onCreated={onFarmCreated} onRecord={onRecord}/></>
  if(currentPage==='reports') return <><PageHeader page="reports" language={language}/><Reports records={records} farm={farm}/></>
  if(currentPage==='health') return <><PageHeader page="health" language={language}/><Health run={async()=>{setBusy(true);setError('');setResult(null);try{const paths=['/health','/ready','/api/v1/disease/capabilities','/api/v1/copilot/capabilities','/api/v1/geospatial/capabilities','/api/v1/twin/capabilities'];const entries=await Promise.all(paths.map(async(path)=>{try{return [path,await request(path)] as const}catch(error){return [path,{status:'unavailable',detail:error instanceof Error?error.message:'Request failed'}] as const}}));const data=Object.fromEntries(entries);setResult(data);onRecord({id:crypto.randomUUID(),label:'System health check',endpoint:'Multiple health endpoints',createdAt:new Date().toISOString(),data:jsonSafe(data)});return data}catch(e){setError(e instanceof Error?e.message:'Unable to check service health.')}finally{setBusy(false)}}} busy={busy} result={result} error={error}/></>
  return <>
    {header}
    {farmRequired&&<div className="notice notice-warn"><MapPin size={17}/><span>Select a farm in the left panel, or add one in Farm Management to use its location and area.</span><button className="text-button" onClick={()=>location.hash='/farms'}>Add farm <ArrowRight size={14}/></button></div>}
    <div className="workspace-grid"><section className="main-workspace">
      {currentPage==='crops'&&<CropForm farm={selectedFarm} values={values} set={set} run={run} busy={busy} coverage={coverage}/>}
      {currentPage==='soil'&&<SoilForm farm={selectedFarm} values={values} set={set} run={run} busy={busy} coverage={coverage}/>}
      {currentPage==='climate'&&<ClimateForm farm={selectedFarm} values={values} set={set} run={run} busy={busy}/>}
      {currentPage==='disease'&&<DiseaseForm run={run} busy={busy} values={values} set={set}/>}
      {currentPage==='market'&&<MarketForm farm={selectedFarm} values={values} set={set} run={run} busy={busy}/>}
      {currentPage==='geospatial'&&<GeospatialForm farm={selectedFarm} run={run} busy={busy} values={values} set={set}/>}
      {currentPage==='twin'&&<TwinForm farm={selectedFarm} values={values} set={set} run={run} busy={busy} coverage={coverage} optimize={false}/>}
      {currentPage==='optimization'&&<TwinForm farm={selectedFarm} values={values} set={set} run={run} busy={busy} coverage={coverage} optimize/>}
      {currentPage==='sustainability'&&<EcoForm farm={selectedFarm} values={values} set={set} run={run} busy={busy}/>}
      {currentPage==='copilot'&&<CopilotForm run={run} busy={busy} language={language}/>}
      {busy&&<button type="button" className="button button-subtle cancel-request" onClick={()=>requestController.current?.abort()}>Cancel request</button>}
      <JsonPanel value={result} error={error}/>
    </section><aside className="context-rail"><ContextCard farm={selectedFarm}/><RecentCard records={records}/><div className="privacy-note"><ShieldCheck size={16}/><span>Your inputs stay in this local workspace. External providers are called only when you choose to share the requested data.</span></div></aside></div>
  </>
}

function Overview({farms,records,onNavigate,onRefresh}:{farms:Farm[];records:ApiRecord[];onNavigate:(id:string)=>void;onRefresh:()=>void}) {
  const [status,setStatus]=useState<'loading'|'online'|'offline'>('loading')
  useEffect(()=>{let alive=true;request('/health').then(()=>alive&&setStatus('online')).catch(()=>alive&&setStatus('offline'));return()=>{alive=false}},[])
  return <><div className="overview-banner"><div><span className="banner-kicker"><Sparkles size={14}/> YOUR FARM, IN FOCUS</span><h2>Better decisions start<br/>with what you know.</h2><p>Bring field observations, regional evidence and practical scenarios into one calm workspace.</p><button className="button button-light" onClick={()=>onNavigate(farms.length?'crops':'farms')}>{farms.length?'Explore crop intelligence':'Add your first farm'}<ArrowRight size={16}/></button></div><div className="banner-art" aria-hidden="true"><div className="sun-disc"/><div className="field-line field-one"/><div className="field-line field-two"/><div className="field-line field-three"/><Sprout className="banner-sprout" size={56}/></div></div>
    <div className="section-title-row"><div><h2>Workspace snapshot</h2><p>Live information from your local EcoReason service.</p></div><button className="button button-subtle" onClick={onRefresh}><RefreshCw size={15}/> Refresh</button></div>
    <div className="metric-grid"><Metric label="Farms in workspace" value={farms.length}/><Metric label="Assessments this session" value={records.length}/><Metric label="API connection" value={<span className={status==='online'?'good-text':status==='offline'?'bad-text':''}>{status==='loading'?'Checking…':status==='online'?'Connected':'Unavailable'}</span>}/><Metric label="Data mode" value="Local" note="No demonstration metrics"/></div>
    <div className="section-title-row"><div><h2>Start with a question</h2><p>Each tool returns results from the connected service.</p></div></div>
    <div className="quick-grid">{[
      ['crops','Compare crops','Screen the crops documented for your region.','Wheat'],['soil','Review soil health','Interpret measurements from a soil test.','FlaskConical'],['climate','Check climate','Review weather information with data provenance.','CloudSun'],['geospatial','Monitor a field','Find a real satellite observation.','Satellite'],
    ].map(([id,title,description,icon])=><button className="quick-card" key={id} onClick={()=>onNavigate(id)}><span className="quick-icon">{icon==='Wheat'?<Wheat/>:icon==='FlaskConical'?<FlaskConical/>:icon==='CloudSun'?<CloudSun/>:<Satellite/>}</span><strong>{title}</strong><span>{description}</span><ArrowRight size={16} className="quick-arrow"/></button>)}</div>
    <div className="section-title-row"><div><h2>Recent assessments</h2><p>Results captured during this browser session.</p></div></div>
    {records.length?<div className="table-card"><div className="table-head"><span>ASSESSMENT</span><span>SERVICE</span><span>WHEN</span></div>{records.slice(0,5).map(record=><div className="table-row" key={record.id}><strong>{record.label}</strong><span>{record.endpoint}</span><time>{new Date(record.createdAt).toLocaleString()}</time></div>)}</div>:<EmptyState title="No assessments yet" detail="Run a crop, soil, climate or satellite assessment to see real results here."/>}
  </>
}

function FarmManagement({farms,coverage,onCreated,onRecord}:{farms:Farm[];coverage:Coverage|null;onCreated:(id?:string)=>void;onRecord:(record:ApiRecord)=>void}) {
  const [v,setV]=useState<Values>({name:'',state:'',district:'',area:'',area_unit:'acre',season:'Kharif',irrigation:false,latitude:'',longitude:''})
  const [err,setErr]=useState('');const [loading,setLoading]=useState(false)
  const update=(k:string,x:string|boolean)=>setV(p=>({...p,[k]:x}))
  async function create(event:React.FormEvent) {event.preventDefault();setLoading(true);setErr('')
    const area=Number(v.area);if(!Number.isFinite(area)||area<=0){setErr('Enter a farm area greater than zero.');setLoading(false);return}
    const lat=optionalNumber(v.latitude),lon=optionalNumber(v.longitude)
    if((lat===undefined)!==(lon===undefined)){setErr('Enter both coordinates, or leave both blank.');setLoading(false);return}
    try{const body={name:String(v.name).trim(),state:String(v.state).trim(),district:String(v.district).trim(),area,area_unit:String(v.area_unit),season:String(v.season),irrigation_available:v.irrigation as boolean,...(lat!==undefined&&lon!==undefined?{coordinates:{latitude:lat,longitude:lon}}:{})}
      const farm=await post<Farm>('/api/v1/farms',body);onRecord({id:crypto.randomUUID(),label:'Farm created',endpoint:'/api/v1/farms',createdAt:new Date().toISOString(),data:jsonSafe(farm)});onCreated(farm.id)
    }catch(e){setErr(e instanceof Error?e.message:'Could not create this farm.')}finally{setLoading(false)}}
  return <div className="stack-lg"><div className="section-title-row compact"><div><h2>Farm profiles</h2><p>Profiles are stored in the local SQLite database.</p></div><span className="count-pill">{farms.length} {farms.length===1?'farm':'farms'}</span></div>
    {farms.length?<div className="farm-list">{farms.map(item=><div className="farm-list-card" key={item.id}><span className="farm-avatar large">{item.name[0]?.toUpperCase()}</span><div><strong>{item.name}</strong><p>{item.district}, {item.state} · {item.area} {item.area_unit}</p><small>{item.season||'Season not set'}{item.irrigation_available===null||item.irrigation_available===undefined?' · Irrigation unknown':item.irrigation_available?' · Irrigated':' · Rainfed'}</small></div><span className="id-tag">{item.id.slice(0,8)}</span></div>)}</div>:<EmptyState title="Create a farm profile" detail="Location, area and season help connect later assessments to the right context."/>}
    <form className="form-card" onSubmit={create}><div className="form-title"><div><h3>Add a farm</h3><p>Only information you provide is saved.</p></div><Plus size={19}/></div><div className="form-grid">
      <Field label="Farm name" value={String(v.name)} onChange={x=>update('name',x)} required placeholder="e.g. North field"/><Field label="State" value={String(v.state)} onChange={x=>update('state',x)} required placeholder="State or UT" suggestions={regionalStates(coverage)}/>
      <Field label="District" value={String(v.district)} onChange={x=>update('district',x)} required placeholder="District" suggestions={regionalDistricts(coverage,String(v.state))}/><Field label="Farm area" value={String(v.area)} onChange={x=>update('area',x)} type="number" min={0.000001} step="any" required/>
      <Field label="Area unit" value={String(v.area_unit)} onChange={x=>update('area_unit',x)} options={['acre','ha']}/><Field label="Season" value={String(v.season)} onChange={x=>update('season',x)} options={['','Kharif','Rabi','Zaid']}/>
      <Field label="Latitude (optional)" value={String(v.latitude)} onChange={x=>update('latitude',x)} type="number" min={-90} max={90} step="any"/><Field label="Longitude (optional)" value={String(v.longitude)} onChange={x=>update('longitude',x)} type="number" min={-180} max={180} step="any"/>
      <Field label="Irrigation" value={Boolean(v.irrigation)} onChange={x=>update('irrigation',x)} type="checkbox" hint="I have irrigation available"/>
    </div>{err&&<div className="form-error" role="alert">{err}</div>}<button className="button button-primary" disabled={loading}>{loading?<LoaderCircle className="spin" size={16}/>:<Plus size={16}/>} Save farm profile</button><p className="form-footnote">This local development API has no authentication or farm ownership isolation. Do not expose it to a public network.</p></form>
  </div>
}

function EmptyState({title,detail}:{title:string;detail:string}){return <div className="empty-state"><span className="empty-icon"><CloudDownload size={20}/></span><strong>{title}</strong><p>{detail}</p></div>}

function FormCard({title,description,children,onSubmit,submit='Run assessment',busy=false}:{title:string;description:string;children:React.ReactNode;onSubmit:(event:React.FormEvent)=>void;submit?:string;busy?:boolean}) {
  return <form className="form-card" onSubmit={onSubmit}><div className="form-title"><div><h3>{title}</h3><p>{description}</p></div><span className="form-icon"><Sparkles size={17}/></span></div><div className="form-grid">{children}</div><div className="form-actions"><button className="button button-primary" disabled={busy}>{busy?<LoaderCircle className="spin" size={16}/>:<ArrowRight size={16}/>} {submit}</button></div></form>
}

function CropForm({farm,values,set,run,busy,coverage}:RegionalFormProps) {
  const state=String(values.state??farm?.state??'')
  const district=String(values.district??farm?.district??'')
  const region=districtCoverage(coverage,state,district)
  const regionalSeasons=region ? seasons.filter(season=>region.crops.some(crop=>crop.seasons.includes(season))) : seasons
  const requestedSeason=String(values.season??farm?.season??'')
  const season=regionalSeasons.includes(requestedSeason) ? requestedSeason : regionalSeasons[0]
  const crops=region?.crops.filter(crop=>crop.seasons.includes(season)).map(crop=>crop.name)??[]
  const crop=crops.includes(String(values.crop)) ? String(values.crop) : ''
  const irrigation=typeof values.irrigation==='boolean' ? values.irrigation : farm?.irrigation_available
  const submit=(event:React.FormEvent)=>{event.preventDefault();void run('/api/v1/crops/recommend',{state,district,season,crop:crop||undefined,area:number(values.area,farm?.area),area_unit:String(values.area_unit||farm?.area_unit||'acre'),irrigation_available:irrigation,soil_type:String(values.soil_type||farm?.soil_type||'')||undefined,average_growing_temperature_c:optionalNumber(values.temperature),growing_period_rainfall_mm:optionalNumber(values.rainfall)},'POST','Regional crop assessment')}
  return <FormCard title="Check crop fit" description="Optional inputs are left out when unknown. Regional coverage is limited to documented entries." onSubmit={submit} busy={busy}>
    <Field label="State" value={state} onChange={v=>set('state',v)} suggestions={regionalStates(coverage)} required/><Field label="District" value={district} onChange={v=>set('district',v)} suggestions={regionalDistricts(coverage,state)} required hint={coverage&&district ? region?'Verified district crop calendar.':'District outside the verified crop registry.' : undefined}/>
    <Field label="Season" value={season} onChange={v=>set('season',v)} options={regionalSeasons}/>{region&&<Field label="Crop filter" value={crop} onChange={v=>set('crop',v)} options={['',...crops]}/>}<Field label="Farm area" value={String(values.area||farm?.area||'')} onChange={v=>set('area',v)} type="number" min={0.000001} step="any" required/>
    <Field label="Unit" value={String(values.area_unit||farm?.area_unit||'acre')} onChange={v=>set('area_unit',v)} options={['acre','ha']}/><Field label="Growing temperature · °C" value={String(values.temperature||'')} onChange={v=>set('temperature',v)} type="number" step="any" placeholder="Optional"/>
    <Field label="Seasonal rainfall · mm" value={String(values.rainfall||'')} onChange={v=>set('rainfall',v)} type="number" min={0} step="any" placeholder="Optional"/><Field label="Soil type" value={String(values.soil_type||farm?.soil_type||'')} onChange={v=>set('soil_type',v)} placeholder="Optional"/>
    <Field label="Irrigation available" value={Boolean(irrigation)} onChange={v=>set('irrigation',v)} type="checkbox" hint="Confirmed irrigation"/>
  </FormCard>
}

function SoilForm({farm,values,set,run,busy,coverage}:RegionalFormProps) {
  const state=String(values.state??farm?.state??'')
  const district=String(values.district??farm?.district??'')
  const region=districtCoverage(coverage,state,district)
  const soilSupported=coverage?.soil_threshold_states.some(name=>sameRegionName(name,state))
  return <FormCard title="Enter soil laboratory results" description="Values remain attributed to their stated source. No fertilizer quantity is inferred." busy={busy} onSubmit={e=>{e.preventDefault();void run('/api/v1/soil/assess',{state,district:district||undefined,crop:String(values.crop||'')||undefined,soil_type:String(values.soil_type||farm?.soil_type||'')||undefined,soil:{provenance:{kind:String(values.provenance||'measured'),source:String(values.source||'Soil laboratory')},ph:optionalNumber(values.ph),organic_carbon_percent:optionalNumber(values.organic_carbon),nitrogen:optionalNumber(values.nitrogen),phosphorus:optionalNumber(values.phosphorus),potassium:optionalNumber(values.potassium),nutrient_unit:[values.nitrogen,values.phosphorus,values.potassium].some(value=>optionalNumber(value)!==undefined)?String(values.nutrient_unit||'kg/ha'):undefined}})}}>
    <Field label="State" value={state} onChange={v=>set('state',v)} suggestions={regionalStates(coverage)} required hint={coverage&&state ? soilSupported?'Some indicators have verified regional bands.':'No published regional soil bands in this registry.' : undefined}/><Field label="District" value={district} onChange={v=>set('district',v)} suggestions={regionalDistricts(coverage,state)}/>
    <Field label="Crop" value={String(values.crop||'')} onChange={v=>set('crop',v)} suggestions={region?.crops.map(crop=>crop.name)}/>
    <Field label="Soil pH" value={String(values.ph||'')} onChange={v=>set('ph',v)} type="number" min={0} max={14} step="any"/><Field label="Organic carbon · %" value={String(values.organic_carbon||'')} onChange={v=>set('organic_carbon',v)} type="number" min={0} step="any"/>
    <Field label="Nitrogen" value={String(values.nitrogen||'')} onChange={v=>set('nitrogen',v)} type="number" min={0} step="any"/><Field label="Phosphorus" value={String(values.phosphorus||'')} onChange={v=>set('phosphorus',v)} type="number" min={0} step="any"/>
    <Field label="Potassium" value={String(values.potassium||'')} onChange={v=>set('potassium',v)} type="number" min={0} step="any"/><Field label="Nutrient unit" value={String(values.nutrient_unit||'kg/ha')} onChange={v=>set('nutrient_unit',v)} options={['kg/ha','mg/kg']}/>
    <Field label="Measurement source" value={String(values.source||'Soil laboratory')} onChange={v=>set('source',v)} required/><Field label="Data type" value={String(values.provenance||'measured')} onChange={v=>set('provenance',v)} options={['measured','user_reported','estimated','demonstration']}/>
  </FormCard>
}

function ClimateForm({farm,values,set,run,busy}:{farm:Farm|null;values:Values;set:(k:string,v:string|boolean)=>void;run:RunRequest;busy:boolean}) {
  const coords=farm?.coordinates
  return <FormCard title="Review a weather window" description="Weather lookup can send coordinates to a configured provider. This endpoint has no request-level consent field, so the dashboard requires explicit consent before calling it." submit="Analyze climate" busy={busy} onSubmit={e=>{e.preventDefault();if(!values.consent)return;void run('/api/v1/climate/assess',{coordinates:{latitude:number(values.latitude,coords?.latitude),longitude:number(values.longitude,coords?.longitude)},state:farm?.state,district:farm?.district,crop:String(values.crop||'')||undefined,growth_stage:String(values.growth_stage||'vegetative')},'POST','Climate assessment')}}>
    <Field label="Latitude" value={String(values.latitude??coords?.latitude??'')} onChange={v=>set('latitude',v)} type="number" min={-90} max={90} step="any" required/><Field label="Longitude" value={String(values.longitude??coords?.longitude??'')} onChange={v=>set('longitude',v)} type="number" min={-180} max={180} step="any" required/>
    <Field label="Crop" value={String(values.crop||'')} onChange={v=>set('crop',v)} options={['',...cropNames]}/><Field label="Growth stage" value={String(values.growth_stage||'vegetative')} onChange={v=>set('growth_stage',v)} options={['sowing','vegetative','flowering','yield_formation','maturity']}/>
    <Field label="Share coordinates for a forecast" value={Boolean(values.consent)} onChange={v=>set('consent',v)} type="checkbox" hint="Allow external weather lookup for this request"/>{!values.consent&&<p className="form-hint full-span">Enable consent before submitting. Local observation-only analysis is not implemented in this screen.</p>}
  </FormCard>
}

function DiseaseForm({run,busy,values,set}:{run:RunRequest;busy:boolean;values:Values;set:(k:string,v:string|boolean)=>void}) {
  const [file,setFile]=useState<File|null>(null);const [preview,setPreview]=useState('');const [capabilities,setCapabilities]=useState<Record<string,unknown>|null>(null);const [fileError,setFileError]=useState('')
  useEffect(()=>{let ok=true;request<Record<string,unknown>>('/api/v1/disease/capabilities').then(v=>ok&&setCapabilities(v)).catch(()=>ok&&setCapabilities({hosted_configuration:'unavailable'}));return()=>{ok=false}},[])
  useEffect(()=>{if(!file){setPreview('');return}const url=URL.createObjectURL(file);setPreview(url);return()=>URL.revokeObjectURL(url)},[file])
  const max=Number(capabilities?.max_image_bytes||4_194_304)
  const select=(next:File|null)=>{setFileError('');if(!next){setFile(null);return}if(!['image/jpeg','image/png','image/webp'].includes(next.type)){setFileError('Choose a JPEG, PNG or WEBP image.');return}if(next.size>max){setFileError(`This image exceeds the service limit of ${(max/1024/1024).toFixed(1)} MB.`);return}setFile(next)}
  return <div className="stack-lg"><div className="capability-strip"><span className={capabilities?.hosted_configuration==='configured_unverified'?'provider-ready':'provider-offline'}><i/>{String(capabilities?.hosted_configuration||'Checking provider')}</span><small>{capabilities?.provider==='groq'?'Hosted vision is configured, but has not been live verified.':'Local image screening is available; hosted vision is not configured.'}</small></div>
    <form className="form-card" onSubmit={e=>{e.preventDefault();if(!file){setFileError('Select a plant image before submitting.');return}const data=new FormData();data.append('image',file);data.append('context',JSON.stringify({crop:String(values.crop||'')||undefined,growth_stage:String(values.stage||'vegetative'),consent_to_hosted:Boolean(values.consent)}));void run('/api/v1/disease/analyze',data,'UPLOAD','Disease screening')}}>
      <div className="form-title"><div><h3>Scan a crop image</h3><p>Use a clear, in-focus image of one affected plant area.</p></div><Upload size={19}/></div>
      <label className={`upload-zone ${preview?'upload-has-image':''}`} htmlFor="disease-image">{preview?<><img src={preview} alt="Selected plant image preview"/><span className="upload-replace">Choose another image</span></>:<><span className="upload-icon"><Upload size={20}/></span><strong>Choose a crop photo</strong><span>JPEG, PNG or WEBP · up to {(max/1024/1024).toFixed(1)} MB</span></>}<input id="disease-image" type="file" accept="image/jpeg,image/png,image/webp" onChange={e=>select(e.currentTarget.files?.[0]||null)} /></label>
      <div className="form-grid"><Field label="Declared crop" value={String(values.crop||'')} onChange={v=>set('crop',v)} options={['',...cropNames.map(x=>x.toLowerCase())]}/><Field label="Growth stage" value={String(values.stage||'vegetative')} onChange={v=>set('stage',v)} options={['sowing','vegetative','flowering','yield_formation','maturity']}/><Field label="Hosted image analysis consent" value={Boolean(values.consent)} onChange={v=>set('consent',v)} type="checkbox" hint="Allow this processed image to be sent to the configured vision provider"/></div>
      {fileError&&<div role="alert" className="form-error">{fileError}</div>}<div className="form-actions"><button className="button button-primary" disabled={busy||!file}>{busy?<LoaderCircle className="spin" size={16}/>:<Sparkles size={16}/>} Analyze symptoms</button></div><p className="form-footnote">A visual screening is not a confirmed diagnosis. Provider-generated confidence values are not calibrated probabilities.</p>
    </form>
  </div>
}

function MarketForm({farm,values,set,run,busy}:{farm:Farm|null;values:Values;set:(k:string,v:string|boolean)=>void;run:RunRequest;busy:boolean}) {
  return <div className="stack-lg"><FormCard title="Find reported mandi prices" description="This feed can return historical records. Check the reporting date on each row." submit="Search prices" busy={busy} onSubmit={e=>{e.preventDefault();if(!values.consent){return}void run('/api/v1/market/prices',{state:String(values.state||farm?.state||''),district:String(values.district||farm?.district||'')||undefined,mandi:String(values.mandi||'')||undefined,commodity:String(values.commodity||''),start:String(values.marketStart||'')||undefined,end:String(values.marketEnd||'')||undefined,offset:number(values.marketOffset,0)})}}>
      <Field label="State" value={String(values.state||farm?.state||'')} onChange={v=>set('state',v)} required/><Field label="District" value={String(values.district||farm?.district||'')} onChange={v=>set('district',v)}/><Field label="Mandi" value={String(values.mandi||'')} onChange={v=>set('mandi',v)}/><Field label="Commodity" value={String(values.commodity||'')} onChange={v=>set('commodity',v)} required placeholder="Commodity name"/><Field label="External market lookup consent" value={Boolean(values.consent)} onChange={v=>set('consent',v)} type="checkbox" hint="Allow this request to contact the configured market provider"/>
      <Field label="From reporting date" value={String(values.marketStart||'')} onChange={v=>set('marketStart',v)} type="date"/><Field label="To reporting date" value={String(values.marketEnd||'')} onChange={v=>set('marketEnd',v)} type="date"/>
      <Field label="Page offset" value={String(values.marketOffset||'0')} onChange={v=>set('marketOffset',v)} type="number" min={0} max={1000000} step={1} hint="Use the returned next offset for the next page."/>
    </FormCard>{!values.consent&&<div className="notice notice-info"><ShieldCheck size={15}/><span>Enable consent above before requesting mandi data. Price lookup sends the commodity and location to the configured provider.</span></div>}
    <FormCard title="Compare a user-defined farm budget" description="Enter your own price, yield and cost assumptions. Calculations are deterministic and labeled as scenario inputs." submit="Calculate profitability" busy={busy} onSubmit={e=>{e.preventDefault();void run('/api/v1/market/profitability',{scenarios:[{crop:String(values.crop||'User scenario'),area:number(values.area,farm?.area),area_unit:String(values.area_unit||farm?.area_unit||'acre'),expected_yield:number(values.yield,0),yield_mass_unit:String(values.yield_unit||'quintal'),yield_basis:'per_acre',price:number(values.price,0),price_unit:String(values.price_unit||'quintal'),cultivation_cost:number(values.cost,0),cost_basis:String(values.cost_unit||'per_acre')}],price_changes_percent:[-20,-10,0,10,20]})}}>
      <Field label="Crop label" value={String(values.crop||'')} onChange={v=>set('crop',v)} required placeholder="Your crop name"/>
      <Field label="Area" value={String(values.area||farm?.area||'')} onChange={v=>set('area',v)} type="number" min={0.000001} step="any" required/><Field label="Area unit" value={String(values.area_unit||farm?.area_unit||'acre')} onChange={v=>set('area_unit',v)} options={['acre','ha']}/><Field label="Expected yield" value={String(values.yield||'')} onChange={v=>set('yield',v)} type="number" min={0} step="any" required/><Field label="Yield unit" value={String(values.yield_unit||'quintal')} onChange={v=>set('yield_unit',v)} options={['kg','quintal']}/><Field label="User-entered market price · ₹" value={String(values.price||'')} onChange={v=>set('price',v)} type="number" min={0} step="any" required/><Field label="Price unit" value={String(values.price_unit||'quintal')} onChange={v=>set('price_unit',v)} options={['kg','quintal']}/><Field label="Cultivation cost · ₹" value={String(values.cost||'')} onChange={v=>set('cost',v)} type="number" min={0} step="any" required/><Field label="Cost basis" value={String(values.cost_unit||'per_acre')} onChange={v=>set('cost_unit',v)} options={['per_acre','per_ha','total']}/>
    </FormCard></div>
}

function polygonToPoints(boundary: Farm['boundary']): [number,number][] {
  if(!boundary)return []
  const ring=boundary.type==='Polygon'?boundary.coordinates[0]:boundary.coordinates[0]?.[0]
  return ring?.slice(0,-1).map(([lng,lat])=>[lat,lng])||[]
}
function pointsToBoundary(points:[number,number][]):GeoJSON.Polygon {
  const coords=points.map(([lat,lng])=>[lng,lat] as [number,number])
  if(coords.length)coords.push([...coords[0]] as [number,number])
  return {type:'Polygon',coordinates:[coords]}
}

function GeospatialForm({farm,run,busy,values,set}:{farm:Farm|null;run:RunRequest;busy:boolean;values:Values;set:(k:string,v:string|boolean)=>void}) {
  const [points,setPoints]=useState<[number,number][]>(()=>polygonToPoints(farm?.boundary||null))
  const [scenes,setScenes]=useState<Record<string,unknown>[]>([])
  const [beforeScene,setBeforeScene]=useState('')
  const [afterScene,setAfterScene]=useState('')
  const [baseMapConsent,setBaseMapConsent]=useState(false)
  const [boundaryEdited,setBoundaryEdited]=useState(false)
  const [searching,setSearching]=useState(false)
  const [localError,setLocalError]=useState('')
  useEffect(()=>{setPoints(polygonToPoints(farm?.boundary||null));setBoundaryEdited(false)},[farm?.id,farm?.boundary])
  const boundary=useMemo(()=>points.length>=3?pointsToBoundary(points):undefined,[points])
  const center:[number,number]=farm?.coordinates?[farm.coordinates.latitude,farm.coordinates.longitude]:points[0]||[22.5,79]
  const region=boundaryEdited&&boundary?{boundary}:farm?.boundary?{farm_id:farm.id}:boundary?{boundary}:{farm_id:farm?.id}
  const runAnalysis=async(sceneId:string)=>{
    await run('/api/v1/geospatial/indices/from-scene',{...region,scene_id:sceneId,start:String(values.start||isoDate(90)),end:String(values.end||isoDate(1)),max_cloud_percent:number(values.cloud,30),consent_to_catalog:true,overlay_index:String(values.index||'NDVI'),crop:String(values.crop||'')||undefined,state:farm?.state,district:farm?.district,season:farm?.season,irrigation_available:farm?.irrigation_available},'POST',`Satellite analysis · ${sceneId}`)
  }
  const discover=async(event:React.FormEvent)=>{event.preventDefault();if(!farm&&!boundary){setLocalError('Select a farm with a saved boundary, or draw at least three points on the map.');return}if(!values.consent){setLocalError('Confirm sharing the farm boundary with the public satellite catalog.');return}setSearching(true);setLocalError('')
    try{const found=await run<{scenes?:Record<string,unknown>[];status?:string}>('/api/v1/geospatial/scenes/search',{...region,start:String(values.start||isoDate(90)),end:String(values.end||isoDate(1)),max_cloud_percent:number(values.cloud,30),limit:10,consent_to_catalog:true},'POST','Sentinel-2 scene search');const items=found?.scenes||[];setScenes(items);const ordered=[...items].sort((a,b)=>Date.parse(String(a.acquired_at||''))-Date.parse(String(b.acquired_at||'')));setBeforeScene(String(ordered[0]?.id||''));setAfterScene(String(ordered.at(-1)?.id||''));const scene=items[0];if(scene&&typeof scene.id==='string')await runAnalysis(scene.id)}finally{setSearching(false)}}
  const compare=()=>{if(!values.consent||!beforeScene||!afterScene||beforeScene===afterScene)return;const dateOf=(id:string)=>Date.parse(String(scenes.find(item=>item.id===id)?.acquired_at||''));if(dateOf(beforeScene)>=dateOf(afterScene)){setLocalError('Choose two different scenes with the earlier observation first.');return}setLocalError('');void run('/api/v1/geospatial/indices/compare-scenes',{...region,before_scene_id:beforeScene,after_scene_id:afterScene,consent_to_catalog:true},'POST','Satellite observation comparison')}
  return <div className="stack-lg"><div className="map-panel"><div className="map-heading"><div><h3>Draw or review your farm boundary</h3><p>Click the map to add points. At least three points make a polygon.</p></div><span className="map-source">Leaflet map</span></div><label className="map-consent"><input type="checkbox" checked={baseMapConsent} onChange={e=>setBaseMapConsent(e.target.checked)}/> Load OpenStreetMap tiles (the map provider receives the viewed tile area)</label><Suspense fallback={<div className="map-loading"><LoaderCircle className="spin"/>Loading map…</div>}><MapPicker center={center} points={points} onAdd={point=>{setBoundaryEdited(true);setPoints(v=>[...v,point])}} onClear={()=>{setBoundaryEdited(true);setPoints([])}} showBaseMap={baseMapConsent}/></Suspense>
      {points.length>0&&<div className="boundary-status">{points.length} boundary points {boundary&&<span>· Polygon ready</span>}</div>}
      {boundary&&<details className="geo-details"><summary>Boundary GeoJSON</summary><pre>{JSON.stringify(boundary,null,2)}</pre><button className="button button-subtle" onClick={()=>{void run('/api/v1/geospatial/boundary/validate',boundary,'POST','Boundary validation')}}>Validate boundary</button>{farm&&<button className="button button-subtle" onClick={()=>{void run(`/api/v1/geospatial/farms/${farm.id}/boundary`,boundary,'PUT','Farm boundary saved')}}>Save boundary to farm</button>}</details>}
    </div>
    <FormCard title="Find and analyze a real observation" description="The service discovers Sentinel-2 L2A scenes, then calculates indices locally from bounded image reads." submit={searching||busy?'Working…':'Find scenes and analyze latest'} busy={searching||busy} onSubmit={discover}>
      <Field label="Observation window · from" value={String(values.start||isoDate(90))} onChange={v=>set('start',v)} type="date" required/><Field label="To" value={String(values.end||isoDate(1))} onChange={v=>set('end',v)} type="date" required/>
      <Field label="Maximum scene cloud cover · %" value={String(values.cloud||30)} onChange={v=>set('cloud',v)} type="number" min={0} max={100}/><Field label="Overlay index" value={String(values.index||'NDVI')} onChange={v=>set('index',v)} options={['NDVI','NDMI','EVI']}/>
      <Field label="Share boundary with catalog" value={Boolean(values.consent)} onChange={v=>set('consent',v)} type="checkbox" hint="Send the farm boundary or its bounding box to Planetary Computer for this search"/>
    </FormCard>
    {localError&&<div className="notice notice-error" role="alert">{localError}</div>}
    {scenes.length>0&&<div className="scene-list"><div className="form-title"><div><h3>Available observations</h3><p>Catalog metadata; cloud cover is scene-wide.</p></div></div>{scenes.map(scene=><div className="scene-row" key={String(scene.id)}><span className="scene-icon"><Satellite size={17}/></span><div><strong>{String(scene.id)}</strong><small>{String(scene.acquired_at||'Date not reported')} · {scene.cloud_percent!==undefined?`${scene.cloud_percent}% cloud`:'cloud cover unavailable'}</small></div><button className="button button-subtle" onClick={()=>void runAnalysis(String(scene.id))}>Analyze <ArrowRight size={14}/></button></div>)}</div>}
    {scenes.length>1&&<div className="form-card"><div className="form-title"><div><h3>Compare two observations</h3><p>Choose dates in chronological order; the service checks spatial and data compatibility.</p></div></div><div className="form-grid"><Field label="Earlier scene" value={beforeScene} onChange={v=>setBeforeScene(String(v))} options={scenes.map(scene=>String(scene.id))}/><Field label="Later scene" value={afterScene} onChange={v=>setAfterScene(String(v))} options={scenes.map(scene=>String(scene.id))}/></div><button className="button button-primary" onClick={compare} disabled={busy||beforeScene===afterScene||!values.consent}>Compare indices <ArrowRight size={15}/></button></div>}
    <div className="notice notice-info"><ShieldCheck size={16}/><span>Only a catalog bounding box and dates are sent for discovery. Raster values are retrieved and processed locally. No synthetic map is displayed.</span></div>
  </div>
}

function TwinForm({farm,values,set,run,busy,optimize,coverage}:RegionalFormProps & {optimize:boolean}) {
  const region=farm ? districtCoverage(coverage,farm.state,farm.district) : undefined
  const scenarioSeasons=region ? seasons.filter(season=>region.crops.some(crop=>crop.seasons.includes(season))) : seasons
  const requestedSeason=String(values.season||farm?.season||'Kharif')
  const cropSeason=scenarioSeasons.includes(requestedSeason) ? requestedSeason : scenarioSeasons[0]
  const documentedCrops=region?.crops.filter(crop=>crop.seasons.includes(cropSeason)).map(crop=>crop.name)??[]
  const cropA=String(values.crop1??documentedCrops[0]??'Maize')
  const cropB=String(values.crop2??documentedCrops[1]??'Groundnut')
  const submit=(event:React.FormEvent)=>{event.preventDefault();if(!farm)return;const scenarios=[cropA,cropB].map((crop,index)=>({name:`${crop} scenario`,crop,economics:{expected_yield:number(values.yield,0),yield_mass_unit:String(values.yield_unit||'quintal'),yield_basis:'per_acre',price:number(index===0?values.price1:values.price2,0),price_unit:String(values.price_unit||'quintal'),cultivation_cost:number(index===0?values.cost1:values.cost2,0),cost_basis:'per_acre'},area:number(values.area,farm.area),area_unit:String(values.area_unit||farm.area_unit),season:cropSeason,irrigation_available:Boolean(values.irrigation??farm.irrigation_available),average_growing_temperature_c:optionalNumber(values.temperature),growing_period_rainfall_mm:optionalNumber(values.rainfall),available_crop_water_mm:optionalNumber(values.water)}));
    const base={farm_id:farm.id,scenarios,baseline_scenario:scenarios[0].name};
    if(optimize){const weights={profitability:number(values.weight_profit,1),soil_suitability:number(values.weight_soil,0),water_efficiency:number(values.weight_water,0),climate_resilience:number(values.weight_climate,0),sustainability:number(values.weight_eco,0)};void run('/api/v1/optimization/crops',{...base,weights,constraints:{require_regional_eligibility:Boolean(values.require_region??true),season:cropSeason,require_irrigation:Boolean(values.require_irrigation)}})
    }else void run('/api/v1/twin/simulate',base,'POST','Digital twin simulation')
  }
  return <div className="stack-lg"><FormCard title={optimize?'Set crop priorities':'Compare farm scenarios'} description="Both alternatives use your assumptions. Missing regional evidence stays visible in the results." submit={optimize?'Rank alternatives':'Compare scenarios'} busy={busy} onSubmit={submit}>
    <Field label="Scenario season" value={cropSeason} onChange={v=>set('season',v)} options={scenarioSeasons}/>
    <Field label="Alternative A · crop" value={cropA} onChange={v=>set('crop1',v)} suggestions={coverage?documentedCrops:cropNames} hint={region?'Suggestions use the verified district and season.':'District coverage is unverified.'} required/><Field label="Alternative B · crop" value={cropB} onChange={v=>set('crop2',v)} suggestions={coverage?documentedCrops:cropNames} required/>
    <Field label="Farm area" value={String(values.area||farm?.area||'')} onChange={v=>set('area',v)} type="number" min={0.000001} step="any" required/><Field label="Area unit" value={String(values.area_unit||farm?.area_unit||'acre')} onChange={v=>set('area_unit',v)} options={['acre','ha']}/>
    <Field label="Expected yield · each crop" value={String(values.yield||'')} onChange={v=>set('yield',v)} type="number" min={0} step="any" required/><Field label="Yield unit" value={String(values.yield_unit||'quintal')} onChange={v=>set('yield_unit',v)} options={['kg','quintal']}/>
    <Field label="Price A · ₹/quintal" value={String(values.price1||'')} onChange={v=>set('price1',v)} type="number" min={0} step="any" required/><Field label="Price B · ₹/quintal" value={String(values.price2||'')} onChange={v=>set('price2',v)} type="number" min={0} step="any" required/>
    <Field label="Cost A · ₹/acre" value={String(values.cost1||'')} onChange={v=>set('cost1',v)} type="number" min={0} step="any" required/><Field label="Cost B · ₹/acre" value={String(values.cost2||'')} onChange={v=>set('cost2',v)} type="number" min={0} step="any" required/>
    <Field label="Growing rainfall · mm" value={String(values.rainfall||'')} onChange={v=>set('rainfall',v)} type="number" min={0} step="any"/><Field label="Growing temperature · °C" value={String(values.temperature||'')} onChange={v=>set('temperature',v)} type="number" step="any"/>
    <Field label="Available crop water · mm" value={String(values.water||'')} onChange={v=>set('water',v)} type="number" min={0} step="any"/><Field label="Irrigation available" value={values.irrigation===undefined?(farm?.irrigation_available??false):Boolean(values.irrigation)} onChange={v=>set('irrigation',v)} type="checkbox" hint="Confirmed irrigation"/>
    {optimize&&<><Field label="Priority · profitability" value={String(values.weight_profit??1)} onChange={v=>set('weight_profit',v)} type="number" min={0} max={100} step="any"/><Field label="Priority · soil suitability" value={String(values.weight_soil??0)} onChange={v=>set('weight_soil',v)} type="number" min={0} max={100} step="any"/><Field label="Priority · water efficiency" value={String(values.weight_water??0)} onChange={v=>set('weight_water',v)} type="number" min={0} max={100} step="any"/><Field label="Priority · climate resilience" value={String(values.weight_climate??0)} onChange={v=>set('weight_climate',v)} type="number" min={0} max={100} step="any"/><Field label="Priority · sustainability" value={String(values.weight_eco??0)} onChange={v=>set('weight_eco',v)} type="number" min={0} max={100} step="any"/><Field label="Require regional eligibility" value={Boolean(values.require_region??true)} onChange={v=>set('require_region',v)} type="checkbox" hint="Only rank candidates supported by the regional registry"/></>}
  </FormCard>{!optimize&&farm&&<div className="form-card"><div className="form-title"><div><h3>Farm snapshot history</h3><p>Save a dated local snapshot of the profile and any sourced context already available. This does not call external providers.</p></div><FileText size={18}/></div><div className="form-actions"><button className="button button-primary" disabled={busy} onClick={()=>void run('/api/v1/twin/snapshot',{farm_id:farm.id},'POST','Farm snapshot captured')}>Capture snapshot</button><button className="button button-subtle" disabled={busy} onClick={()=>void run(`/api/v1/twin/snapshots/${farm.id}`)}>View snapshot history</button></div></div>}</div>
}

function EcoForm({farm,values,set,run,busy}:{farm:Farm|null;values:Values;set:(k:string,v:string|boolean)=>void;run:RunRequest;busy:boolean}) {
  return <FormCard title="Screen sustainability indicators" description="Enter sourced management information. Missing data is excluded and may withhold the overall score." submit="Assess EcoScore" busy={busy} onSubmit={e=>{e.preventDefault();void run('/api/v1/sustainability/assess',{farm_id:farm?.id,provenance:{kind:'user_reported',source:String(values.source||'Farmer-provided management information')},...(optionalNumber(values.irrigation_use)!==undefined?{irrigation_m3_per_ha:number(values.irrigation_use),irrigation_reference_m3_per_ha:number(values.irrigation_ref)}:{}),...(optionalNumber(values.n_use)!==undefined?{synthetic_n_kg_per_ha:number(values.n_use),synthetic_n_reference_kg_per_ha:number(values.n_ref)}:{}),protective_cover_percent:optionalNumber(values.cover),habitat_area_percent:optionalNumber(values.habitat),crop_history:[]})}}>
    <Field label="Information source" value={String(values.source||'Farmer-provided management information')} onChange={v=>set('source',v)} required/><Field label="Irrigation use · m³/ha" value={String(values.irrigation_use||'')} onChange={v=>set('irrigation_use',v)} type="number" min={0} step="any"/><Field label="Irrigation reference · m³/ha" value={String(values.irrigation_ref||'')} onChange={v=>set('irrigation_ref',v)} type="number" min={0.001} step="any"/><Field label="Synthetic N use · kg/ha" value={String(values.n_use||'')} onChange={v=>set('n_use',v)} type="number" min={0} step="any"/><Field label="Synthetic N reference · kg/ha" value={String(values.n_ref||'')} onChange={v=>set('n_ref',v)} type="number" min={0.001} step="any"/><Field label="Protective ground cover · %" value={String(values.cover||'')} onChange={v=>set('cover',v)} type="number" min={0} max={100} step="any"/><Field label="Habitat area · %" value={String(values.habitat||'')} onChange={v=>set('habitat',v)} type="number" min={0} max={100} step="any"/>
  </FormCard>
}

function CopilotForm({run,busy,language}:{run:RunRequest;busy:boolean;language:'en'|'hi'}) {
  const [messages,setMessages]=useState<{role:'user'|'assistant';text:string;data?:Record<string,unknown>}[]>([])
  const [text,setText]=useState('');const [session,setSession]=useState('');const [tool,setTool]=useState('');const [args,setArgs]=useState('');const [consent,setConsent]=useState(false);const [providerConsent,setProviderConsent]=useState(false)
  const submit=async(event:React.FormEvent)=>{event.preventDefault();if(!text.trim())return;let parsed:Record<string,unknown>={};try{parsed=args.trim()?JSON.parse(args):{}}catch{setMessages(v=>[...v,{role:'assistant',text:'Tool inputs must be valid JSON.'}]);return}
    const user=text.trim();setText('');setMessages(v=>[...v,{role:'user',text:user}]);const answer=await run<{session_id:string;answer:string;provider_status:string;executed_tools:unknown[];citations:unknown[];uncertainty:string;processing_latency_ms:number}>('/api/v1/copilot/chat',{message:user,session_id:session||undefined,language,requested_tools:tool?[tool]:[],arguments:tool?{[tool]:parsed}:{},consent:{external_weather:consent,external_market:consent,satellite_catalog:consent,hosted_image:consent,hosted_routing:providerConsent}},'POST','Agricultural copilot')
    if(answer){setSession(answer.session_id);setMessages(v=>[...v,{role:'assistant',text:answer.answer,data:answer as unknown as Record<string,unknown>}])}}
  return <div className="copilot-layout"><div className="chat-card"><div className="chat-head"><span className="copilot-avatar"><Sparkles size={18}/></span><div><strong>EcoReason agricultural copilot</strong><small><i/> Local deterministic reasoning · Hindi & English</small></div><span className="local-badge">TOOLS CONTROLLED</span></div><div className="chat-messages" aria-live="polite">{messages.length===0&&<div className="chat-welcome"><span className="welcome-orbit"><Sprout size={26}/></span><h3>How can I help with your farm?</h3><p>Ask about a crop, soil reading or weather concern. Results depend on the evidence available in connected services.</p><div className="suggestion-row"><button onClick={()=>setText('What is known about rice blast?')}>Rice blast evidence</button><button onClick={()=>setText('Which crops are documented for my region?')}>Regional crops</button></div></div>}{messages.map((message,index)=><div key={index} className={`chat-message ${message.role}`}><span className="message-avatar">{message.role==='user'?'You':'ER'}</span><div className="message-body"><p>{message.text}</p>{message.data&&<div className="chat-meta"><span>Provider: {String(message.data.provider_status||'unknown')}</span><span>Uncertainty: {String(message.data.uncertainty||'not specified')}</span><span>{String(message.data.processing_latency_ms||'')} ms</span><details><summary>Tools & citations</summary><pre>{JSON.stringify({executed_tools:message.data.executed_tools,citations:message.data.citations},null,2)}</pre></details></div>}</div></div>)}</div><form onSubmit={submit} className="chat-compose"><textarea value={text} onChange={e=>setText(e.target.value)} placeholder="Ask about your farm… / अपने खेत के बारे में पूछें" rows={2} maxLength={1000}/><button className="button button-primary" disabled={busy||!text.trim()} aria-label="Send message">{busy?<LoaderCircle className="spin" size={17}/>:<Send size={17}/>}</button><small>Answers may be incomplete. Check cited sources and tool results.</small></form></div>
    <aside className="chat-settings"><h3>Assistant controls</h3><p>Set an optional tool when you want a specific service to run.</p><Field label="Tool" value={tool} onChange={v=>setTool(String(v))} options={['','crop','soil','climate','market','satellite','twin','simulate','optimize','ecoscore','knowledge']}/>{tool&&<Field label="Tool arguments · JSON" value={args} onChange={v=>setArgs(String(v))} type="textarea" placeholder="{}"/>}<Field label="External data consent" value={consent} onChange={v=>setConsent(Boolean(v))} type="checkbox" hint="Allow external weather, market or satellite services when requested"/><Field label="Hosted message routing" value={providerConsent} onChange={v=>setProviderConsent(Boolean(v))} type="checkbox" hint="Allow ambiguous routing text to be sent to configured hosted provider"/><div className="notice notice-info"><ShieldCheck size={15}/><span>Hosted provider status and deterministic synthesis are shown with each response.</span></div><button className="text-button" onClick={()=>{setMessages([]);setSession('')}}>Clear this session</button></aside>
  </div>
}

function ContextCard({farm}:{farm:Farm|null}){return <div className="rail-card"><div className="rail-heading"><span className="rail-icon"><MapPin size={16}/></span><strong>Farm context</strong></div>{farm?<><h3>{farm.name}</h3><p>{farm.district}, {farm.state}</p><div className="context-facts"><span><b>{farm.area}</b> {farm.area_unit}</span><span>{farm.season||'Season not set'}</span><span>{farm.coordinates?`${farm.coordinates.latitude.toFixed(3)}, ${farm.coordinates.longitude.toFixed(3)}`:'No coordinates'}</span></div></>:<EmptyState title="No farm selected" detail="Choose or create a farm to add context."/>}</div>}
function RecentCard({records}:{records:ApiRecord[]}){return <div className="rail-card"><div className="rail-heading"><span className="rail-icon"><Activity size={16}/></span><strong>Recent activity</strong></div>{records.slice(0,3).map(record=><div className="rail-record" key={record.id}><span className="record-dot"/><div><strong>{record.label}</strong><small>{new Date(record.createdAt).toLocaleTimeString()}</small></div></div>)}{records.length===0&&<p className="muted">Assessment activity will appear here.</p>}</div>}

function Health({run,busy,result,error}:{run:()=>Promise<unknown>;busy:boolean;result:unknown;error:string}) {
  return <div className="stack-lg"><div className="notice notice-warn"><ShieldCheck size={17}/><span>Authentication and farm ownership isolation are not implemented. Keep the backend bound to 127.0.0.1 and do not expose this workspace to a network.</span></div><div className="form-card"><div className="form-title"><div><h3>Service readiness</h3><p>Check API health and the available provider capability endpoints.</p></div></div><button className="button button-primary" disabled={busy} onClick={()=>void run()}>{busy?<LoaderCircle className="spin" size={16}/>:<RefreshCw size={16}/>} Run local checks</button><JsonPanel value={result} error={error}/></div><div className="notice notice-info"><CircleHelp size={16}/><span>Health results do not include provider secrets or establish agricultural model accuracy.</span></div></div>
}

function Reports({records,farm}:{records:ApiRecord[];farm:Farm|null}) {
  const [notice,setNotice]=useState('')
  const download=async()=>{if(!records.length){setNotice('Run at least one assessment before creating a report.');return}try{const {downloadAssessmentPdf}=await import('./reportPdf');downloadAssessmentPdf(records,farm);setNotice('PDF downloaded with the results currently available in this browser session.')}catch(e){setNotice(e instanceof Error?e.message:'Unable to create the PDF report.')}}
  return <div className="stack-lg"><div className="report-banner"><span className="report-icon"><FileText size={23}/></span><div><h2>Build a farm assessment report</h2><p>The report includes completed assessments from this browser session only. It will not create missing results.</p></div><button className="button button-primary" onClick={download} disabled={!records.length}><ArrowDownToLine size={16}/> Download PDF</button></div>
    <div className="section-title-row compact"><div><h2>Included API results</h2><p>{records.length} result{records.length===1?'':'s'} available · {farm?`Farm: ${farm.name}`:'No farm selected'}</p></div></div>
    {records.length?<div className="report-list">{records.map(record=><div className="report-row" key={record.id}><span className="status-check"><Check size={14}/></span><div><strong>{record.label}</strong><small>{record.endpoint}</small></div><time>{new Date(record.createdAt).toLocaleString()}</time></div>)}</div>:<EmptyState title="No validated results to include" detail="Complete an assessment using one of the connected intelligence tools first."/>}
    {notice&&<div className="notice notice-info" role="status">{notice}</div>}<div className="notice notice-warn"><CircleHelp size={16}/><span>PDF uses a standard Latin font; Hindi output is not embedded. No diagnosis, price or satellite metrics are synthesized to fill gaps.</span></div>
  </div>
}
