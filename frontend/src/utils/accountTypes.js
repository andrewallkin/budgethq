export const ACCOUNT_TYPES = [
    { value: 'transactional', label: 'Transactional' },
    { value: 'savings', label: 'Savings' },
    { value: 'loan', label: 'Loan' },
]

export const accountTypeLabel = (value) => ACCOUNT_TYPES.find((type) => type.value === value)?.label || value
