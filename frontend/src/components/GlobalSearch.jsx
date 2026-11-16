import { useState, useEffect, useRef, useCallback } from 'react';
import { useLocation } from 'wouter';
import axios from '../lib/apiClient';
import { Search, X, TrendingUp, Building2, Loader2 } from 'lucide-react';

// Simple debounce hook
function useDebounce(value, delay) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(t);
  }, [value, delay]);
  return debounced;
}

export default function GlobalSearch() {
  const [, navigate] = useLocation();
  const [query, setQuery]         = useState('');
  const [results, setResults]     = useState([]);
  const [loading, setLoading]     = useState(false);
  const [error, setError]         = useState('');
  const [open, setOpen]           = useState(false);
  const [activeIdx, setActiveIdx] = useState(-1);

  const inputRef    = useRef(null);
  const containerRef = useRef(null);
  const debouncedQ  = useDebounce(query.trim(), 200);

  // ── Fetch results ────────────────────────────────────────────────────────
  useEffect(() => {
    if (!debouncedQ) { setResults([]); setLoading(false); setError(''); return undefined; }
    const controller = new AbortController();
    setLoading(true);
    setError('');
    axios.get('/api/search', { params: { q: debouncedQ, limit: 8 }, signal: controller.signal })
      .then(res => { setResults(res.data); setActiveIdx(-1); })
      .catch((requestError) => {
        if (requestError?.code === 'ERR_CANCELED') return;
        setResults([]);
        setError('搜尋服務暫時無法使用，請稍後再試。');
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [debouncedQ]);

  // ── Close on outside click ───────────────────────────────────────────────
  useEffect(() => {
    const handler = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, []);

  // ── Keyboard: Ctrl+K / Cmd+K to focus ──────────────────────────────────
  useEffect(() => {
    const handler = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        inputRef.current?.focus();
        setOpen(true);
      }
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, []);

  const goTo = useCallback((ticker) => {
    navigate(`/stock/${ticker}`);
    setQuery('');
    setResults([]);
    setOpen(false);
    inputRef.current?.blur();
  }, [navigate]);

  const handleKeyDown = (e) => {
    if (!open || !results.length) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIdx(i => Math.min(i + 1, results.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIdx(i => Math.max(i - 1, -1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const target = activeIdx >= 0 ? results[activeIdx] : results[0];
      if (target) goTo(target.ticker);
    } else if (e.key === 'Escape') {
      setOpen(false);
      inputRef.current?.blur();
    }
  };

  const showDropdown = open && (loading || error || results.length > 0 || (debouncedQ && !loading));
  const activeOptionId = activeIdx >= 0 ? `global-search-option-${activeIdx}` : undefined;

  return (
    <div ref={containerRef} className="relative w-full sm:w-72">
      {/* Input */}
      <div className={`flex min-h-10 items-center gap-2 rounded-[var(--radius-control)] border px-3 py-1.5 ${
        open
          ? 'border-[var(--color-accent)] bg-[var(--color-surface)]'
          : 'border-[var(--color-rule)] bg-[var(--color-paper-2)] hover:border-[var(--color-rule-strong)]'
      }`}>
        {loading
          ? <Loader2 size={14} className="text-[var(--text-muted)] shrink-0 animate-spin" />
          : <Search size={14} className="text-[var(--text-muted)] shrink-0" />
        }
        <input
          ref={inputRef}
          type="text"
          value={query}
          aria-label="Global stock search"
          role="combobox"
          aria-expanded={showDropdown}
          aria-controls="global-search-results"
          aria-autocomplete="list"
          aria-activedescendant={activeOptionId}
          aria-busy={loading}
          aria-describedby="global-search-status"
          placeholder="Search ticker or company…"
          className="flex-1 bg-transparent text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] outline-none min-w-0"
          onFocus={() => setOpen(true)}
          onChange={e => { setQuery(e.target.value); setOpen(true); }}
          onKeyDown={handleKeyDown}
          autoComplete="off"
          spellCheck="false"
        />
        {query ? (
          <button type="button" aria-label="清除搜尋" onClick={() => { setQuery(''); setResults([]); setError(''); inputRef.current?.focus(); }}
            className="-mr-2 inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-[var(--radius-control)] text-[var(--color-muted)] hover:bg-[var(--color-paper-3)] hover:text-[var(--color-ink)]">
            <X size={13} />
          </button>
        ) : (
          <kbd className="hidden sm:inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-[var(--radius-control)] text-[10px] font-medium text-[var(--color-muted)] border border-[var(--color-rule)] bg-[var(--color-surface)]">
            ⌘K
          </kbd>
        )}
      </div>

      {/* Dropdown */}
      {showDropdown && (
        <div id="global-search-results" role="listbox" aria-label="股票搜尋結果" className="global-search-popover absolute top-full mt-2 left-0 right-0 z-[var(--z-dropdown)] rounded-[var(--radius-card)] border border-[var(--color-rule)] bg-[var(--color-surface)] shadow-[0_1px_2px_var(--card-shadow)] overflow-hidden">
          {loading && (
            <div className="flex items-center justify-center py-6 text-xs text-[var(--text-muted)] gap-2">
              <Loader2 size={14} className="animate-spin" /> Searching…
            </div>
          )}

          {!loading && error && (
            <div className="flex items-start gap-2 px-4 py-4 text-xs text-[var(--color-negative)]" role="alert">
              <span>{error}</span>
            </div>
          )}

          {!loading && !error && results.length === 0 && debouncedQ && (
            <div className="py-6 text-center text-xs text-[var(--text-muted)]">
              No results for <span className="font-semibold text-[var(--text-primary)]">"{debouncedQ}"</span>
            </div>
          )}

          {!loading && results.length > 0 && (
            <ul className="py-1 max-h-72 overflow-y-auto">
              {results.map((r, idx) => (
                <li key={r.ticker}>
                  <button
                    id={`global-search-option-${idx}`}
                    type="button"
                    role="option"
                    aria-selected={idx === activeIdx}
                    onMouseEnter={() => setActiveIdx(idx)}
                    onMouseDown={(e) => { e.preventDefault(); goTo(r.ticker); }}
                    className={`w-full flex items-center gap-3 px-3 py-2.5 text-left ${
                      idx === activeIdx
                        ? 'bg-[var(--color-accent-soft)]'
                        : 'hover:bg-[var(--color-paper-2)]'
                    }`}
                  >
                    {/* Ticker badge */}
                    <div className="shrink-0 w-10 h-10 rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-graphite)] flex items-center justify-center">
                      <TrendingUp size={14} className="text-[var(--color-accent)]" />
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-bold text-sm font-mono text-[var(--text-primary)]">{r.ticker}</span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded-[var(--radius-control)] bg-[var(--color-paper-2)] text-[var(--color-muted)] font-medium truncate max-w-[120px]">
                          {r.industry}
                        </span>
                      </div>
                      <p className="text-xs text-[var(--text-muted)] truncate mt-0.5">{r.company_name}</p>
                    </div>
                    <Building2 size={13} className={`shrink-0 transition-opacity ${idx === activeIdx ? 'opacity-60 text-[var(--accent-cyan)]' : 'opacity-0'}`} />
                  </button>
                </li>
              ))}
            </ul>
          )}

          {/* Footer hint */}
          {!loading && results.length > 0 && (
            <div className="flex items-center gap-3 px-3 py-2 border-t border-[var(--color-rule)] bg-[var(--color-paper-2)]">
              <span className="text-[10px] text-[var(--text-muted)] flex items-center gap-1">
                <kbd className="px-1 py-0.5 rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-surface)] font-mono">↑↓</kbd>
                navigate
              </span>
              <span className="text-[10px] text-[var(--text-muted)] flex items-center gap-1">
                <kbd className="px-1 py-0.5 rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-surface)] font-mono">↵</kbd>
                open
              </span>
              <span className="text-[10px] text-[var(--text-muted)] flex items-center gap-1">
                <kbd className="px-1 py-0.5 rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-surface)] font-mono">esc</kbd>
                close
              </span>
            </div>
          )}
        </div>
      )}
      <span id="global-search-status" className="sr-only" aria-live="polite">
        {loading ? '搜尋中' : error || (debouncedQ ? `找到 ${results.length} 筆結果` : '')}
      </span>
    </div>
  );
}
