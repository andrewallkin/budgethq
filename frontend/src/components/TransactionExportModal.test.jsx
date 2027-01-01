import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import axios from 'axios'
import TransactionExportModal from './TransactionExportModal'

let pdf
let downloads
beforeEach(() => {
    pdf = async () => ({ data: new Blob(['%PDF']) })
    downloads = []
    vi.spyOn(axios, 'get').mockImplementation(async (url) =>
        url === '/api/budget/period/current' ? { data: { end_year: 2027, end_month: 1 } } : pdf(),
    )
    URL.createObjectURL = () => 'blob:test'
    URL.revokeObjectURL = () => {}
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click() { downloads.push(this.download) })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

const pdfCalls = () => axios.get.mock.calls.map(([url]) => url).filter((url) => url.endsWith('/pdf'))

test('downloads the current period unless another is chosen', async () => {
    const onClose = vi.fn()
    render(<TransactionExportModal isOpen onClose={onClose} />)
    await screen.findByRole('button', { name: 'Next period' })
    await userEvent.click(screen.getByRole('button', { name: 'Download' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    await userEvent.click(screen.getByRole('button', { name: 'Previous period' }))
    await userEvent.click(screen.getByRole('button', { name: 'Download' }))
    await waitFor(() => expect(downloads).toEqual(['budgethq-2027-01.pdf', 'budgethq-2026-12.pdf']))
    expect(pdfCalls()).toEqual(['/api/budget/period/2027/1/pdf', '/api/budget/period/2026/12/pdf'])
})

test('opens on the period the page shows', async () => {
    render(<TransactionExportModal isOpen onClose={() => {}} initialPeriod="2026-10" />)
    await userEvent.click(screen.getByRole('button', { name: 'Download' }))
    await waitFor(() => expect(pdfCalls()).toEqual(['/api/budget/period/2026/10/pdf']))
})

test('a failed download shows an error and stays open', async () => {
    const onClose = vi.fn()
    pdf = async () => { throw new Error('Network Error') }
    render(<TransactionExportModal isOpen onClose={onClose} initialPeriod="2027-01" />)
    await userEvent.click(screen.getByRole('button', { name: 'Download' }))
    expect((await screen.findByRole('alert')).textContent).toBe('Could not download the PDF. Try again.')
    expect(onClose).not.toHaveBeenCalled()
    expect(downloads).toEqual([])
})
