import { lazy, Suspense, useEffect, useRef } from 'react';
import { Route, Switch, Redirect, useLocation, useSearch } from 'wouter';
import Navbar from './components/Navbar';
import MacNotifier from './components/MacNotifier';
import StockChatDock from './components/StockChatDock';
import Home from './pages/Home';

const ValuationList = lazy(() => import('./pages/ValuationList'));
const StockDetail = lazy(() => import('./pages/StockDetail'));
const StockMetrics = lazy(() => import('./pages/StockMetrics'));
const StockFinancials = lazy(() => import('./pages/StockFinancials'));
const StockStatistics = lazy(() => import('./pages/StockStatistics'));
const StockRatios = lazy(() => import('./pages/StockRatios'));
const StockForecast = lazy(() => import('./pages/StockForecast'));
const StockDCF = lazy(() => import('./pages/StockDCF'));
const AddStock = lazy(() => import('./pages/AddStock'));
const StockPE = lazy(() => import('./pages/StockPE'));
const SignalWatchlist = lazy(() => import('./pages/SignalWatchlist'));
const PortfolioList = lazy(() => import('./pages/PortfolioList'));
const PortfolioDetail = lazy(() => import('./pages/PortfolioDetail'));
const GSheetPortfolio = lazy(() => import('./pages/GSheetPortfolio'));
const EarningsCalendar = lazy(() => import('./pages/EarningsCalendar'));
const EarningsConclusions = lazy(() => import('./pages/EarningsConclusions'));
const EarningsTheses = lazy(() => import('./pages/EarningsTheses'));
const StockSegments = lazy(() => import('./pages/StockSegments'));
const Compare = lazy(() => import('./pages/Compare'));
const PriceAlerts = lazy(() => import('./pages/PriceAlerts'));
const Watchlists = lazy(() => import('./pages/Watchlists'));
const MarketDetail = lazy(() => import('./pages/MarketDetail'));
const MimiWatchlist = lazy(() => import('./pages/MimiWatchlist'));
const Macro = lazy(() => import('./pages/Macro'));
const Sectors = lazy(() => import('./pages/Sectors'));
const StockOptions = lazy(() => import('./pages/StockOptions'));
const OptionsFlow = lazy(() => import('./pages/OptionsFlow'));
const LiveDesk = lazy(() => import('./pages/LiveDesk'));
const StockAIAnalysis = lazy(() => import('./pages/StockAIAnalysis'));
const StockPeers = lazy(() => import('./pages/StockPeers'));
import StockEarningsNotes from './pages/StockEarningsNotes';
const WarRoom = lazy(() => import('./pages/WarRoom'));
const PostMarketReview = lazy(() => import('./pages/PostMarketReview'));
const QaLog = lazy(() => import('./pages/QaLog'));
const Notes = lazy(() => import('./pages/Notes'));
const FinanceNotes = lazy(() => import('./pages/FinanceNotes'));
const VideoNotes = lazy(() => import('./pages/VideoNotes'));
const PodcastNotes = lazy(() => import('./pages/PodcastNotes'));

// 舊每日報告的書籤：帶著原本的分頁去對應的新位置
function BriefingRedirect() {
  const q = new URLSearchParams(useSearch() || '');
  const tab = q.get('tab');
  const section = q.get('section');
  let to = '/war-room';
  if (tab === 'notes') to = '/war-room?panel=news';
  else if (tab === 'market') to = section === 'warroom' || section === 'scan' ? '/review' : '/war-room?panel=digest';
  else if (tab === 'review' || tab === 'ai') to = '/review';
  return <Redirect to={to} replace />;
}

function PageLoader() {
  return (
    <div className="container py-6" role="status" aria-live="polite" aria-label="頁面載入中">
      <div className="route-loader" aria-hidden="true">
        <div className="route-loader__heading" />
        <div className="route-loader__meta" />
        <div className="route-loader__grid">
          {Array.from({ length: 6 }).map((_, index) => <div key={index} className="route-loader__card" />)}
        </div>
      </div>
      <span className="sr-only">頁面載入中…</span>
    </div>
  );
}

function App() {
  const [location] = useLocation();
  const mainRef = useRef(null);

  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      mainRef.current?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [location]);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">跳到主要內容</a>
      <Navbar />
      <MacNotifier />
      <StockChatDock />
      <main ref={mainRef} id="main-content" className="app-main" tabIndex="-1">
        <Suspense fallback={<PageLoader />}>
          <Switch>
            <Route path="/" component={Home} />
            <Route path="/valuations" component={ValuationList} />
            <Route path="/stock/:ticker" component={StockDetail} />
            <Route path="/stock/:ticker/metrics" component={StockMetrics} />
            <Route path="/stock/:ticker/statistics" component={StockStatistics} />
            <Route path="/stock/:ticker/ratios" component={StockRatios} />
            <Route path="/stock/:ticker/forecast" component={StockForecast} />
            <Route path="/stock/:ticker/dcf" component={StockDCF} />
            <Route path="/stock/:ticker/pe" component={StockPE} />
            <Route path="/stock/:ticker/options" component={StockOptions} />
            <Route path="/stock/:ticker/peers" component={StockPeers} />
            <Route path="/stock/:ticker/ai" component={StockAIAnalysis} />
            <Route path="/stock/:ticker/earnings-notes" component={StockEarningsNotes} />
            <Route path="/stock/:ticker/segments" component={StockSegments} />
            <Route path="/stock/:ticker/financials" component={StockFinancials} />
            <Route path="/qa" component={QaLog} />
            <Route path="/macro" component={Macro} />
            <Route path="/sectors" component={Sectors} />
            <Route path="/earnings" component={EarningsCalendar} />
            <Route path="/earnings-conclusions" component={EarningsConclusions} />
            <Route path="/earnings-theses" component={EarningsTheses} />
            <Route path="/compare" component={Compare} />
            <Route path="/alerts" component={PriceAlerts} />
            <Route path="/watchlists" component={Watchlists} />
            <Route path="/market/:symbol" component={MarketDetail} />
            <Route path="/signals" component={SignalWatchlist} />
            <Route path="/portfolio/gsheet" component={GSheetPortfolio} />
            <Route path="/portfolio/:id" component={PortfolioDetail} />
            <Route path="/portfolio" component={PortfolioList} />
            {/* 每日報告（/briefing）2026-09-07 併進戰情室：總覽＝戰情室本身、
                市場新聞＝新聞線面板、市場個股＝市場日報面板、持倉復盤＝/review */}
            <Route path="/briefing" component={BriefingRedirect} />
            {/* 舊書籤：直接進完整版的對應分頁，不再繞經 Portfolio 頁 */}
            <Route path="/market-digest"><Redirect to="/war-room?panel=digest" /></Route>
            {/* 電子報筆記全文：戰情室只有截斷的 TL;DR，全文在這頁讀 */}
            <Route path="/notes" component={Notes} />
            <Route path="/finance-digest" component={FinanceNotes} />
            <Route path="/video-notes" component={VideoNotes} />
            <Route path="/video-notes/stock/:ticker" component={VideoNotes} />
            <Route path="/video-notes/:video" component={VideoNotes} />
            <Route path="/podcast-notes" component={PodcastNotes} />
            <Route path="/podcast-notes/:episode" component={PodcastNotes} />
            {/* 復盤的完整畫面只有一份，在 /review —— 每日報告不再重畫一次 */}
            <Route path="/ai-report"><Redirect to="/review" /></Route>
            <Route path="/war-room" component={WarRoom} />
            <Route path="/options-flow" component={OptionsFlow} />
            <Route path="/live" component={LiveDesk} />
            <Route path="/review" component={PostMarketReview} />
            <Route path="/mimi-watchlist" component={MimiWatchlist} />
            <Route path="/add-stock" component={AddStock} />
            <Route>
              <div className="container py-20 text-center text-[var(--text-muted)]">404 - Not Found</div>
            </Route>
          </Switch>
        </Suspense>
      </main>
    </div>
  );
}

export default App;
