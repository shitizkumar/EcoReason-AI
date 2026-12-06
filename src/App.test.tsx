import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from './App'
import { post, request } from './api/client'

vi.mock('./api/client', () => ({
  request: vi.fn(), post: vi.fn(), jsonSafe: (value: unknown) => JSON.parse(JSON.stringify(value)),
}))

const farm = { id: 'a2eb5bb3-12c3-4f62-9e19-d64d2b563011', name: 'North field', state: 'Tamil Nadu', district: 'Coimbatore', area: 2, area_unit: 'acre', season: 'Kharif', coordinates: { latitude: 11.0168, longitude: 76.9558 }, irrigation_available: true }

describe('dashboard workflows', () => {
  beforeAll(async () => {
    await import('./features/Workspace')
  }, 30_000)

  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    window.location.hash = ''
    vi.mocked(request).mockImplementation(async (path) => {
      if (path === '/api/v1/farms?limit=100') return { items: [farm] } as never
      if (path === '/api/v1/disease/capabilities') return { provider: 'disabled', hosted_configuration: 'disabled', max_image_bytes: 4194304 } as never
      if (path === '/health') return { status: 'ok' } as never
      if (path === '/api/v1/crops/coverage') return { districts: [
        { state: 'Tamil Nadu', district: 'Coimbatore', crops: [{ name: 'Maize', seasons: ['Kharif'] }] },
        { state: 'Maharashtra', district: 'Nashik', crops: [{ name: 'Onion', seasons: ['Rabi'] }] },
      ], soil_threshold_states: ['Tamil Nadu', 'Punjab'] } as never
      return {} as never
    })
  })

  it('navigates through the real service pages and shows the local farm', async () => {
    const user = userEvent.setup()
    render(<App />)
    expect(await screen.findByText('North field')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Soil laboratory/i }))
    expect(await screen.findByRole('heading', { name: 'Soil health laboratory' })).toBeInTheDocument()
    expect(screen.getByText(/sourced screening assessment/i)).toBeInTheDocument()
  })

  it('validates farm coordinates and posts a farm profile through the API client', async () => {
    const user = userEvent.setup()
    vi.mocked(post).mockResolvedValueOnce({ ...farm, id: 'b2eb5bb3-12c3-4f62-9e19-d64d2b563012' })
    render(<App />)
    await user.click(screen.getByRole('button', { name: /Farm management/i }))
    await screen.findByRole('heading', { name: 'Your farms' })
    await user.type(screen.getByLabelText(/Farm name/), 'West field')
    await user.type(screen.getByLabelText(/^State/), 'Tamil Nadu')
    await user.type(screen.getByLabelText(/^District/), 'Coimbatore')
    await user.type(screen.getByLabelText(/Farm area/), '3')
    await user.type(screen.getByLabelText(/Latitude/), '11')
    await user.click(screen.getByRole('button', { name: /Save farm profile/i }))
    expect(await screen.findByText('Enter both coordinates, or leave both blank.')).toBeInTheDocument()
    await user.clear(screen.getByLabelText(/Latitude/))
    await user.click(screen.getByRole('button', { name: /Save farm profile/i }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/v1/farms', expect.objectContaining({ name: 'West field', area: 3 })))
  })

  it('requires explicit consent before sending coordinates to the climate endpoint', async () => {
    const user = userEvent.setup()
    render(<App />)
    await user.click(screen.getByRole('button', { name: /Climate monitor/i }))
    await screen.findByRole('heading', { name: 'Climate monitor' })
    await user.click(screen.getByRole('button', { name: /Analyze climate/i }))
    expect(post).not.toHaveBeenCalled()
    await user.click(screen.getByRole('checkbox', { name: /Share coordinates/i }))
    await user.click(screen.getByRole('button', { name: /Analyze climate/i }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/v1/climate/assess', expect.objectContaining({ coordinates: farm.coordinates }), expect.any(AbortSignal)))
  })

  it('displays escaped copilot content and citations from the API response', async () => {
    const user = userEvent.setup()
    vi.mocked(post).mockResolvedValueOnce({ session_id: 'A'.repeat(43), answer: '<script>not executable</script>', provider_status: 'disabled', executed_tools: [], citations: [], uncertainty: 'partial', processing_latency_ms: 4 })
    window.history.replaceState(null, '', '#/copilot')
    render(<App />)
    const message = await screen.findByPlaceholderText(/Ask about your farm/)
    fireEvent.change(message, { target: { value: 'What do you know?' } })
    await user.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/v1/copilot/chat', expect.objectContaining({ message: 'What do you know?' }), expect.any(AbortSignal)))
    expect(await screen.findByText((_, element) => element?.tagName === 'P' && element.textContent === '<script>not executable</script>')).toBeInTheDocument()
    expect(document.querySelector('script:not([type="module"])')).not.toBeInTheDocument()
  })

  it('keeps report download unavailable until API results exist', async () => {
    window.history.replaceState(null, '', '#/reports')
    render(<App />)
    expect(await screen.findByRole('button', { name: /Download PDF/i })).toBeDisabled()
    expect(screen.getByText(/No validated results to include/i)).toBeInTheDocument()
  })

  it('uses backend district coverage to offer regional crops and seasons', async () => {
    window.history.replaceState(null, '', '#/crops')
    render(<App />)
    await screen.findByText('Verified district crop calendar.')
    const state = screen.getByLabelText(/^State/)
    const district = screen.getByLabelText(/^District/)
    fireEvent.change(state, { target: { value: 'Maharashtra' } })
    fireEvent.change(district, { target: { value: 'Nashik' } })
    expect(screen.getByLabelText('Season')).toHaveValue('Rabi')
    expect(screen.getByRole('option', {name:'Onion'})).toBeInTheDocument()
    fireEvent.change(district, { target: { value: 'Pune' } })
    expect(screen.getByText('District outside the verified crop registry.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Crop filter')).not.toBeInTheDocument()
  })
})
