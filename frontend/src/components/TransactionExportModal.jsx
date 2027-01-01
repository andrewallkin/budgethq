import { useEffect, useState } from 'react'
import axios from 'axios'
import { Download } from 'lucide-react'
import { PeriodSwitcher, monthKeyFromParts } from './PeriodSwitcher'
import { PaperDialog, paperBtnGhost, paperBtnPrimary, paperEyebrow } from './appUi'

async function errorText(err) {
    try {
        // The request asks for a file, so an error arrives as one too.
        const data = err.response?.data
        const detail = JSON.parse(data instanceof Blob ? await data.text() : '{}').detail
        if (typeof detail === 'string') return detail
    } catch {
        // Not JSON, so use the general message.
    }
    return 'Could not download the PDF. Try again.'
}

function saveFile(data, filename) {
    const url = URL.createObjectURL(new Blob([data], { type: 'application/pdf' }))
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
}

/** Downloads one budget period as a PDF, the same file the external API returns. */
export default function TransactionExportModal({ isOpen, onClose, initialPeriod = null }) {
    const [current, setCurrent] = useState(null)
    const [period, setPeriod] = useState(initialPeriod)
    const [downloading, setDownloading] = useState(false)
    const [error, setError] = useState('')

    useEffect(() => {
        if (!isOpen) return undefined
        let active = true
        setError('')
        setPeriod(initialPeriod)
        axios
            .get('/api/budget/period/current')
            .then(({ data }) => {
                if (!active) return
                const key = monthKeyFromParts(data.end_year, data.end_month)
                setCurrent(key)
                setPeriod((chosen) => chosen || key)
            })
            .catch(() => {
                if (active && !initialPeriod) setError('Could not load the budget periods. Close this and try again.')
            })
        return () => {
            active = false
        }
    }, [isOpen, initialPeriod])

    const handleDownload = async () => {
        setError('')
        setDownloading(true)
        try {
            const [year, month] = period.split('-').map(Number)
            const response = await axios.get(`/api/budget/period/${year}/${month}/pdf`, { responseType: 'blob' })
            saveFile(response.data, `budgethq-${period}.pdf`)
            onClose()
        } catch (err) {
            setError(await errorText(err))
        } finally {
            setDownloading(false)
        }
    }

    return (
        <PaperDialog
            open={isOpen}
            onClose={onClose}
            title="Export PDF"
            description="Download the budget, covers and transactions for one period"
            disableClose={downloading}
            footer={
                <>
                    <button type="button" onClick={onClose} disabled={downloading} className={paperBtnGhost}>
                        Cancel
                    </button>
                    <button type="button" onClick={handleDownload} disabled={downloading || !period} className={paperBtnPrimary}>
                        <Download className="h-4 w-4" aria-hidden="true" />
                        {downloading ? 'Preparing…' : 'Download'}
                    </button>
                </>
            }
        >
            <p className={`${paperEyebrow} mb-2`}>Budget period</p>
            {period ? (
                <div className="flex justify-start">
                    <PeriodSwitcher
                        value={period}
                        isCurrent={!current || period === current}
                        onChange={setPeriod}
                        onCurrent={() => setPeriod(current)}
                    />
                </div>
            ) : error ? null : (
                <p className="text-sm text-[var(--paper-muted)]">Loading periods…</p>
            )}
            {error ? <p role="alert" className="mt-4 text-sm text-[var(--paper-brick)]">{error}</p> : null}
        </PaperDialog>
    )
}
