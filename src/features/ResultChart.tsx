import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

export default function ResultChart({value}:{value:unknown}) {
  if(!value||typeof value!=='object'||Array.isArray(value))return null
  const root=value as Record<string,unknown>
  const twin=Array.isArray(root.scenarios)?root.scenarios:null
  const optimization=Array.isArray(root.alternatives)?root.alternatives:null
  const satellite=root.result&&typeof root.result==='object'?root.result as Record<string,unknown>:root
  const indices=satellite.indices&&typeof satellite.indices==='object'?satellite.indices as Record<string,unknown>:null
  const data=twin?.map((item,index)=>{const row=item as Record<string,unknown>;const assumptions=row.assumptions as Record<string,unknown>|undefined;const economics=row.economics as Record<string,unknown>|undefined;return {name:String(assumptions?.crop||row.crop||`Scenario ${index+1}`),value:Number(economics?.net_profit_inr??economics?.net_profit_inr_per_ha)}}).filter(item=>Number.isFinite(item.value))
    ||optimization?.map(item=>{const row=item as Record<string,unknown>;return{name:String(row.crop||row.scenario),value:Number(row.score)}}).filter(item=>Number.isFinite(item.value))
    ||(indices?Object.entries(indices).map(([name,stats])=>({name,value:Number((stats as Record<string,unknown>).mean)})).filter(item=>Number.isFinite(item.value)):[])
  if(!data?.length)return null
  const label=indices?'Mean vegetation index':optimization?'Optimization score':'Net profit (INR)'
  return <div className="chart-panel"><div className="chart-caption"><strong>{label}</strong><span>Values returned by the service</span></div><ResponsiveContainer width="100%" height={185}><BarChart data={data} margin={{top:8,right:8,bottom:0,left:0}}><CartesianGrid stroke="#edf1ed" vertical={false}/><XAxis dataKey="name" tick={{fontSize:9,fill:'#7d8980'}} axisLine={false} tickLine={false}/><YAxis tick={{fontSize:8,fill:'#929c94'}} axisLine={false} tickLine={false} width={42}/><Tooltip formatter={(entry)=>[Number(entry).toLocaleString(undefined,{maximumFractionDigits:2}),label]}/><Bar dataKey="value" fill="#43865b" radius={[4,4,0,0]} maxBarSize={44}/></BarChart></ResponsiveContainer></div>
}
