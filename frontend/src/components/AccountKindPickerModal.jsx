import { ACCOUNT_KINDS } from '../utils/accountTypes'
import { PaperDialog, paperBtnGhost } from './appUi'

export default function AccountKindPickerModal({ open, title, value, onClose, onChoose }) {
    return (
        <PaperDialog
            open={open}
            onClose={onClose}
            title={title}
            footer={<button type="button" onClick={onClose} className={paperBtnGhost}>Cancel</button>}
        >
            <ul className="space-y-1">
                {ACCOUNT_KINDS.map((kind) => (
                    <li key={kind.value}>
                        <button
                            type="button"
                            onClick={() => onChoose(kind.value)}
                            className={`flex w-full cursor-pointer items-center justify-between rounded-md border px-3 py-3 text-left text-sm transition-colors hover:bg-[var(--paper-canvas)] ${
                                value === kind.value
                                    ? 'border-[var(--paper-ink)]/30 bg-[var(--paper-canvas)]/60 font-medium'
                                    : 'border-[var(--paper-line)]'
                            }`}
                        >
                            {kind.label}
                            {value === kind.value ? <span className="text-xs text-[var(--paper-muted)]">Current</span> : null}
                        </button>
                    </li>
                ))}
            </ul>
            <p className="mt-4 text-xs leading-relaxed text-[var(--paper-muted)]">
                Emergency fund is a savings account used on the Emergency Savings page. Everyday accounts can be set as primary for daily spending.
            </p>
        </PaperDialog>
    )
}