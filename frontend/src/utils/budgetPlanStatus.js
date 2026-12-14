function sourcePeriodLabel(year, month) {
    if (!year || !month) return 'an earlier period'
    return new Date(year, month - 1, 1).toLocaleDateString('en-ZA', { month: 'long', year: 'numeric' })
}

export function budgetPlanStatus(plan, { includeSaved = true } = {}) {
    if (!plan?.plan_source || plan.plan_source === 'empty') return ''

    const source = sourcePeriodLabel(plan.source_period_end_year, plan.source_period_end_month)
    let text = ''
    if (plan.plan_source === 'carried_back') {
        text = `No budget was saved for this period. Showing ${source}, the earliest one saved.`
    } else if (plan.plan_source === 'inherited') {
        text = `Using ${source}'s plan`
    } else if (plan.plan_source === 'saved' && includeSaved) {
        text = 'Saved for this period'
    }

    if (!text) return ''
    if (plan.editable === false) return `${text} View only.`
    return text
}
