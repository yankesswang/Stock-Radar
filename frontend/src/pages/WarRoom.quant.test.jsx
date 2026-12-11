import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { OpportunityCard } from './WarRoom';

describe('Opportunity quantitative context', () => {
  const opportunity = {
    ticker: 'AAPL', direction: 'long', setup: 'momentum_breakout', action: 'watch',
    signal_score: 0.7, conviction: 0.5,
    quant_context: {
      status: 'ok', role: 'descriptive_only', as_of: '2026-12-04',
      factors: { momentum_63: 0.123, annualized_volatility_63: 0.25 },
    },
  };

  it('renders momentum, realized volatility and provenance date without a win probability', () => {
    const html = renderToStaticMarkup(<OpportunityCard o={opportunity} onSelect={() => {}} />);
    expect(html).toContain('63日動能 +12.3%');
    expect(html).toContain('年化波動 25.0%');
    expect(html).toContain('2026-12-04');
    expect(html).toContain('不代表勝率或買賣指令');
  });

  it('keeps legacy and stale journals renderable without displaying current factor context', () => {
    for (const quant_context of [undefined, { ...opportunity.quant_context, status: 'stale' }]) {
      const html = renderToStaticMarkup(<OpportunityCard o={{ ...opportunity, quant_context }} onSelect={() => {}} />);
      expect(html).toContain('AAPL');
      expect(html).not.toContain('63日動能');
    }
  });
});
