import { jsPDF } from 'jspdf'
import type { ApiRecord, Farm } from '../types'

function printable(value: unknown) {
  return JSON.stringify(value, (key, item) => key === 'png_base64' || key === 'masks' || key === 'valid_base64' || key === 'invalid_base64' ? undefined : item, 2)
    .replace(/[^\x20-\x7E\n\r\t]/g, '?')
}

function findOverlay(value: unknown): { png_base64: string; index?: string; grid?: { crs?: string; bounds?: number[] } } | undefined {
  if (!value || typeof value !== 'object') return undefined
  if (Array.isArray(value)) { for (const item of value) { const found=findOverlay(item); if(found)return found } return undefined }
  const object=value as Record<string,unknown>
  const overlay=object.overlay as {png_base64?:string;index?:string;grid?:{crs?:string;bounds?:number[]}}|undefined
  if(overlay?.png_base64)return overlay as {png_base64:string;index?:string;grid?:{crs?:string;bounds?:number[]}}
  for(const item of Object.values(object)){const found=findOverlay(item);if(found)return found}
  return undefined
}

export function downloadAssessmentPdf(records:ApiRecord[],farm:Farm|null,now=new Date()) {
  if(!records.length)throw new Error('Run at least one assessment before creating a report.')
  const pdf=new jsPDF({unit:'mm',format:'a4'});const left=18,width=174;let y=20;const pageH=277
  const write=(text:string,size=10,style='normal')=>{pdf.setFont('helvetica',style);pdf.setFontSize(size);const lines=pdf.splitTextToSize(text,width) as string[];if(y+lines.length*(size*.45+1)>pageH){pdf.addPage();y=20}pdf.text(lines,left,y);y+=lines.length*(size*.45+1)+2}
  write('ECOREASON · AGRICULTURAL ASSESSMENT',9,'bold');y+=3;write(farm?.name||'Farm assessment',22,'bold');write(`${farm?`${farm.district}, ${farm.state} · ${farm.area} ${farm.area_unit}`:'No farm profile selected'} · Generated ${now.toLocaleString()}`,10);y+=3
  write('This report contains only results returned by the EcoReason API during this browser session. Missing sections have not been filled with estimates.',9);y+=4
  const references=new Map<string,string>()
  records.forEach((record,index)=>{if(y>pageH-30){pdf.addPage();y=20}write(`${index+1}. ${record.label}`,14,'bold');write(`Endpoint: ${record.endpoint} · ${new Date(record.createdAt).toLocaleString()}`,8);write(printable(record.data).slice(0,16000),8)
    const walk=(value:unknown)=>{if(!value||typeof value!=='object')return;if(Array.isArray(value)){value.forEach(walk);return}for(const [key,item] of Object.entries(value as Record<string,unknown>)){if(key==='url'&&typeof item==='string'&&item.startsWith('https://'))references.set(item,item);walk(item)}};walk(record.data)
    const overlay=findOverlay(record.data);if(overlay){if(y>pageH-85){pdf.addPage();y=20}write(`Satellite overlay returned by the service · ${overlay.index||'vegetation index'} · CRS ${overlay.grid?.crs||'not reported'}`,8,'bold');pdf.addImage(`data:image/png;base64,${overlay.png_base64}`,'PNG',left,y,width,60);y+=64;write(`Raster bounds: ${overlay.grid?.bounds?.join(', ')||'not reported'}`,8)}
  })
  if(references.size){y+=3;write('Evidence URLs returned by connected services',12,'bold');[...references.keys()].forEach(url=>write(url,8))}
  if(y>pageH-25){pdf.addPage();y=20}y+=3;write('Limitations',12,'bold');write('This report does not certify a diagnosis, crop yield, sustainability rating or field outcome. Review each result’s provenance, uncertainty and applicability before acting. Hindi text is not embedded in the PDF font.',9)
  pdf.save(`ecoreason-assessment-${now.toISOString().slice(0,10)}.pdf`)
}
