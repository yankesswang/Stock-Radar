import { describe, expect, it } from 'vitest';
import {
  C,
  actionRank,
  actionStyle,
  fmt,
  normPortfolio,
  oppActionRank,
  setupMeta,
  quantContextLabel,
} from './warRoomDomain';

describe('War Room domain rules', () => {
  it('formats descriptive decimal factors and suppresses unavailable or invalid data', () => {
    const context = { status: 'ok', role: 'descriptive_only', factors: { momentum_63: .123, annualized_volatility_63: .25 } };
    expect(quantContextLabel(context)).toBe('63日動能 +12.3% · 年化波動 25.0%');
    expect(quantContextLabel({ ...context, status: 'stale' })).toBeNull();
    expect(quantContextLabel({ ...context, factors: { momentum_63: null, annualized_volatility_63: .25 } })).toBeNull();
    expect(quantContextLabel({ ...context, factors: { momentum_63: .2, annualized_volatility_63: Infinity } })).toBeNull();
    expect(quantContextLabel(undefined)).toBeNull();
  });
  it('normalizes missing portfolio names into the visible fallback bucket', () => {
    expect(normPortfolio('')).toBe('OTHER');
    expect(normPortfolio('Core')).toBe('Core');
  });

  it('keeps actionable directives ahead of hold directives', () => {
    expect(actionRank('open')).toBeLessThan(actionRank('hold'));
    expect(oppActionRank('buy')).toBeLessThan(oppActionRank('avoid'));
  });

  it('provides safe display fallbacks for unknown API values', () => {
    expect(actionStyle('future_action').label).toBe('future action');
    expect(setupMeta('future_setup').color).toBe(C.muted);
    expect(fmt(null)).toBe('—');
  });
});
