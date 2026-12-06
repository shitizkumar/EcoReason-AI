export type Json = null | boolean | number | string | Json[] | { [key: string]: Json }

export interface Farm {
  id: string
  name: string
  state: string
  district: string
  area: number
  area_unit: 'acre' | 'ha'
  season?: 'Kharif' | 'Rabi' | 'Zaid' | null
  coordinates?: { latitude: number; longitude: number } | null
  irrigation_available?: boolean | null
  soil_type?: string | null
  boundary?: GeoJSON.Polygon | GeoJSON.MultiPolygon | null
}

export interface ApiRecord {
  id: string
  label: string
  endpoint: string
  createdAt: string
  data: Json
}

export interface ApiFailure extends Error {
  status?: number
  details?: unknown
}
