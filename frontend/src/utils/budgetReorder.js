// Reorder helpers for budget line items within one section (needs, wants or
// savings). They never mutate the input array and never touch other sections.

// Move `index` one slot up or down within the list. Returns the same list
// reference when the move is a no-op (top or bottom, or an out-of-range index).
export function moveItem(list, index, direction) {
    const targetIndex = direction === 'up' ? index - 1 : index + 1
    return moveTo(list, index, targetIndex)
}

// Move the item at `fromIndex` to `toIndex` (the item ends up exactly at that
// position in the new list). Returns the same list reference when the move is
// a no-op.
export function moveTo(list, fromIndex, toIndex) {
    if (!Array.isArray(list)) return list
    if (!Number.isInteger(fromIndex) || !Number.isInteger(toIndex)) return list
    if (fromIndex < 0 || fromIndex >= list.length) return list
    if (toIndex < 0 || toIndex >= list.length) return list
    if (fromIndex === toIndex) return list
    const next = [...list]
    const [item] = next.splice(fromIndex, 1)
    next.splice(toIndex, 0, item)
    return next
}
