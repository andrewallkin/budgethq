import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import axios from 'axios'
import HomeOverview from './HomeOverview'
import { formatCurrency } from '../utils/numberFormatting'

// The page uses non-breaking spaces, which Testing Library reads as plain ones.
const plain = (text) => text.replace(/\s/g, ' ')
const money = (value) => plain(formatCurrency(value))

vi.mock('../components/BlurredValue', () => ({ default: ({ children }) => <span>{children}</span> }))
vi.mock('../config/featureFlags', () => ({ SHOW_EMERGENCY_SAVINGS_UI: true }))

afterEach(() => { cleanup(); vi.restoreAllMocks() })

test('uses the server budget and keeps excluded lines out of the emergency target', async () => {
    const answers = {
        '/api/budget/default_user': {
            salary: 50000,
            needs: [{ amount: 1000 }, { amount: 700, excluded: true }],
            wants: [],
            savings: [{ amount: 300, excluded: true }],
        },
        '/api/emergency-savings/default_user': { target_months: 6, current_fund: 3000 },
        '/api/budget/comparison': { budget: 1000 },
        '/api/budget/safe-to-spend': { safe_to_spend: 10925.61 },
    }
    vi.spyOn(axios, 'get').mockImplementation(async (url) => ({ data: answers[url] ?? null }))
    render(<MemoryRouter><HomeOverview /></MemoryRouter>)
    expect(await screen.findByText(money(10925.61))).toBeTruthy()
    const spending = screen.getByText('Budget for spending').closest('div')
    expect(plain(spending.textContent)).toContain(money(1000))
    expect(plain(spending.textContent)).toContain('excluded lines')
    expect(plain(screen.getByText(/^50% of/).textContent)).toContain(money(6000))
})

test('asks for missing account types, because totals depend on them', async () => {
    const answers = { '/api/investec/accounts': [{ id: 4, account_name: 'Vehicle Finance', is_active: true, account_type: null }] }
    vi.spyOn(axios, 'get').mockImplementation(async (url) => ({ data: answers[url] ?? null }))
    render(<MemoryRouter><HomeOverview /></MemoryRouter>)
    expect((await screen.findByRole('region', { name: 'Set account type' })).textContent).toContain('Vehicle Finance')
})
