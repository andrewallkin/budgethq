import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { MoreHorizontal } from 'lucide-react'
import { paperIconBtn } from './appUi'

const GAP = 6
const PAD = 8
const MAX_HEIGHT = 280
const MIN_WIDTH = 11 * 16

function placeMenu(button, align) {
    const rect = button.getBoundingClientRect()
    const spaceBelow = window.innerHeight - rect.bottom - GAP - PAD
    const spaceAbove = rect.top - GAP - PAD
    const openUp = spaceBelow < MAX_HEIGHT && spaceAbove > spaceBelow
    const room = Math.max(0, openUp ? spaceAbove : spaceBelow)
    const width = Math.min(Math.max(rect.width, MIN_WIDTH), window.innerWidth - PAD * 2)
    const maxLeft = Math.max(PAD, window.innerWidth - width - PAD)
    const preferredLeft = align === 'right' ? rect.right - width : rect.left
    const left = Math.min(Math.max(PAD, preferredLeft), maxLeft)

    if (openUp) {
        return {
            width,
            left,
            maxHeight: Math.min(MAX_HEIGHT, room),
            top: 'auto',
            bottom: window.innerHeight - rect.top + GAP,
        }
    }
    return {
        width,
        left,
        maxHeight: Math.min(MAX_HEIGHT, room),
        top: rect.bottom + GAP,
        bottom: 'auto',
    }
}

export default function AccountActionsMenu({ label, items, align = 'right' }) {
    const [open, setOpen] = useState(false)
    const [placement, setPlacement] = useState(null)
    const ref = useRef(null)
    const buttonRef = useRef(null)
    const menuRef = useRef(null)

    useLayoutEffect(() => {
        if (!open) return undefined
        const place = () => {
            if (buttonRef.current) setPlacement(placeMenu(buttonRef.current, align))
        }
        place()
        const onPointer = (event) => {
            if (ref.current?.contains(event.target) || menuRef.current?.contains(event.target)) return
            setOpen(false)
        }
        const onKey = (event) => {
            if (event.key === 'Escape') setOpen(false)
        }
        document.addEventListener('mousedown', onPointer)
        document.addEventListener('keydown', onKey)
        window.addEventListener('resize', place)
        window.addEventListener('scroll', place, true)
        return () => {
            document.removeEventListener('mousedown', onPointer)
            document.removeEventListener('keydown', onKey)
            window.removeEventListener('resize', place)
            window.removeEventListener('scroll', place, true)
        }
    }, [open, align])

    return (
        <div className="relative shrink-0" ref={ref}>
            <button
                ref={buttonRef}
                type="button"
                className={paperIconBtn}
                aria-haspopup="menu"
                aria-expanded={open}
                aria-label={label}
                onClick={() => setOpen((current) => !current)}
            >
                <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
            </button>
            {open && placement
                ? createPortal(
                    <div
                        ref={menuRef}
                        role="menu"
                        style={{
                            top: placement.top,
                            bottom: placement.bottom,
                            left: placement.left,
                            width: placement.width,
                            maxHeight: placement.maxHeight,
                        }}
                        className="fixed z-50 overflow-y-auto overscroll-contain rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] py-1 shadow-md"
                    >
                        {items.map((item, index) => {
                            if (item.separator) {
                                return <div key={`sep-${index}`} className="my-1 border-t border-[var(--paper-line)]" role="none" />
                            }
                            return (
                                <button
                                    key={item.key}
                                    type="button"
                                    role="menuitem"
                                    disabled={item.disabled}
                                    onClick={() => {
                                        if (!item.disabled) {
                                            item.onClick?.()
                                            setOpen(false)
                                        }
                                    }}
                                    className={`flex w-full cursor-pointer px-3 py-2.5 text-left text-sm transition-colors hover:bg-[var(--paper-canvas)] disabled:cursor-not-allowed disabled:opacity-50 ${
                                        item.danger ? 'text-[var(--paper-brick)]' : 'text-[var(--paper-ink)]'
                                    }`}
                                >
                                    {item.label}
                                </button>
                            )
                        })}
                    </div>,
                    document.body,
                )
                : null}
        </div>
    )
}