import { useMemo } from 'react'
import { CircleMarker, MapContainer, Polygon, TileLayer, useMapEvents } from 'react-leaflet'
import type { LatLngTuple } from 'leaflet'

function ClickCapture({ add }: { add: (point: [number, number]) => void }) {
  useMapEvents({ click: (event) => add([event.latlng.lat, event.latlng.lng]) })
  return null
}

export default function MapPicker({ center, points, onAdd, onClear, showBaseMap }: {
  center: [number, number]
  points: [number, number][]
  onAdd: (point: [number, number]) => void
  onClear: () => void
  showBaseMap: boolean
}) {
  const validBoundary = useMemo(() => points.length >= 3, [points.length])
  const positions = points.map(([lat, lng]) => [lat, lng] as LatLngTuple)
  return <div className="map-frame">
    <MapContainer center={center} zoom={12} scrollWheelZoom className="farm-map">
      {showBaseMap&&<TileLayer attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />}
      <ClickCapture add={onAdd} />
      {validBoundary && <Polygon positions={positions} pathOptions={{ color: '#2e7b51', fillColor: '#83b995', fillOpacity: 0.24, weight: 2 }} />}
      {!validBoundary && positions.map((point, index) => <CircleMarker key={`${point[0]}-${point[1]}-${index}`} center={point} radius={5} pathOptions={{ color: '#21784b', fillColor: '#fff', fillOpacity: 1 }} />)}
    </MapContainer>
    {showBaseMap&&<div className="map-attribution">Map data &copy; OpenStreetMap contributors</div>}
    <button type="button" className="map-clear" onClick={onClear}>Clear points</button>
  </div>
}
