export function transactionListFromResponse(data) {
    if (Array.isArray(data)) return data
    if (data && Array.isArray(data.transactions)) return data.transactions
    return []
}

export function hiddenCountFromResponse(data) {
    if (data && typeof data.hidden_count === 'number') return data.hidden_count
    return 0
}
