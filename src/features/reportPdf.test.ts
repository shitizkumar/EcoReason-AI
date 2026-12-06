import { afterEach, describe, expect, it, vi } from 'vitest'
const pdfMocks=vi.hoisted(()=>({save:vi.fn(),addImage:vi.fn()}))
vi.mock('jspdf',()=>({jsPDF:class {
  setFont=vi.fn();setFontSize=vi.fn();splitTextToSize=(value:string)=>[value];text=vi.fn();addPage=vi.fn();
  addImage=pdfMocks.addImage;save=pdfMocks.save;
}}))
import { downloadAssessmentPdf } from './reportPdf'

describe('validated agricultural reports', () => {
  afterEach(() => {vi.restoreAllMocks();pdfMocks.save.mockReset();pdfMocks.addImage.mockReset()})

  it('refuses empty reports and exports available backend results and raster overlays', () => {
    expect(() => downloadAssessmentPdf([], null)).toThrow(/at least one assessment/i)
    downloadAssessmentPdf([{
      id:'test-record',label:'Satellite analysis',endpoint:'/api/v1/geospatial/indices/from-scene',createdAt:'2026-12-01T10:00:00Z',
      data:{status:'processed',result:{indices:{NDVI:{mean:0.55}},overlay:{index:'NDVI',png_base64:'iVBORw0KGgo=',grid:{crs:'EPSG:4326',bounds:[1,2,3,4]}}},evidence:[{title:'Source',url:'https://example.org/source'}]},
    }],null,new Date('2026-12-05T00:00:00Z'))
    expect(pdfMocks.save).toHaveBeenCalledWith('ecoreason-assessment-2026-12-05.pdf')
    expect(pdfMocks.addImage).toHaveBeenCalledOnce()
  })
})
