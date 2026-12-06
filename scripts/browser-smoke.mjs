import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import { chromium } from 'playwright'

const base = process.env.ECOREASON_FRONTEND_URL || 'http://127.0.0.1:5173'
const edge = process.env.ECOREASON_EDGE_PATH || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
const browser = await chromium.launch({ executablePath: edge, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true })
const faults = []
const farmName = `Browser smoke farm ${Date.now()}`
page.on('pageerror', (error) => faults.push(error.message))

try {
  await page.goto(base, { waitUntil: 'domcontentloaded' })
  await page.getByRole('heading', { name: 'Good morning, farmer' }).waitFor()
  await page.getByRole('button', { name: 'Farm management' }).click()
  await page.getByRole('heading', { name: 'Your farms' }).waitFor()
  await page.locator('label:has-text("Farm name") input').fill(farmName)
  await page.locator('label:has-text("State") input').fill('Tamil Nadu')
  await page.locator('label:has-text("District") input').fill('Coimbatore')
  await page.locator('label:has-text("Farm area") input').fill('2')
  await page.locator('label:has-text("I have irrigation available") input').check()
  await page.getByRole('button', { name: /Save farm profile/ }).click()
  await page.locator('#main-content').getByText(farmName, { exact: true }).waitFor()

  await page.getByRole('button', { name: 'Crop intelligence' }).click()
  await page.waitForFunction(() => location.hash === '#/crops')
  await page.getByRole('heading', { name: 'Regional crop intelligence' }).waitFor()
  await page.locator('label:has-text("Growing temperature") input').fill('25')
  await page.locator('label:has-text("Seasonal rainfall") input').fill('400')
  await page.getByRole('button', { name: /Run assessment/ }).click()
  await page.locator('.result-panel').waitFor({ timeout: 30_000 })
  const response = await page.locator('.result-panel').innerText()
  if (!response.includes('ranked') && !response.includes('unsupported_region')) {
    throw new Error('Crop assessment did not return a recognized backend status.')
  }

  await page.getByRole('button', { name: /^Reports$/ }).click()
  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: /Download PDF/ }).click()
  const download = await downloadPromise
  if (!download.suggestedFilename().endsWith('.pdf')) throw new Error('Report download was not a PDF.')

  await page.getByRole('button', { name: 'Satellite monitor' }).click()
  const map = page.locator('.leaflet-container')
  await map.waitFor()
  await map.click({ position: { x: 110, y: 120 } })
  await map.click({ position: { x: 200, y: 125 } })
  await map.click({ position: { x: 155, y: 205 } })
  await page.getByText(/Polygon ready/).waitFor()
  await page.getByText('Boundary GeoJSON').click()
  await page.getByRole('button', { name: 'Validate boundary' }).click()
  await page.locator('.result-panel').waitFor()
  const boundaryResult = await page.locator('.result-panel').innerText()
  if (!boundaryResult.toLowerCase().includes('area')) throw new Error(`Boundary validation did not return geodesic area data: ${boundaryResult}`)

  await page.getByRole('button', { name: 'Overview' }).click()
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: 'Open navigation' }).waitFor()
  await mkdir(resolve('artifacts'), { recursive: true })
  await page.screenshot({ path: resolve('artifacts/m9-overview-mobile.png'), fullPage: true })
  if (faults.length) throw new Error(`Browser runtime errors: ${faults.join('; ')}`)
  console.log(JSON.stringify({
    status: 'passed',
    browser: 'Microsoft Edge',
    workflows: ['farm profile creation', 'regional crop API assessment', 'PDF report download', 'interactive polygon validation', 'mobile navigation render'],
    screenshot: 'artifacts/m9-overview-mobile.png',
  }, null, 2))
} finally {
  await browser.close()
}
