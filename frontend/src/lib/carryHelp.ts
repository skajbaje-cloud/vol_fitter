// Dividends tab: what each column is, in the words its tooltip uses.
import type { Curve } from "./carry";

export const CURVE_HELP: Record<Curve, string> = {
  mark: "The dividends and flat repo in the contribution on screen, before any change you've made since.",
  lseg: "LSEG's dividends on LSEG's dates, with repo flat at the discounting spread. Nothing here is fitted to the options.",
  forwards: "Implied, with restrictions, so it can't hit every forward:\n"
    + "• dividends stay on their dates in the last contribution, or LSEG's if there is none\n"
    + "• amounts are held near LSEG's, or near yours where you typed one; announced ones don't move\n"
    + "• dividends between the same two expiries move together\n"
    + "• one flat repo for every expiry, held near the discounting spread",
  rlhf: "Dividends and repo proposed by the model trained on your contributions.",
};

export const HELP = {
  expiry: "Expiries with enough strikes quoted on both the call and the put to read a forward. Click one to chart it.",
  since: "Your dividends going ex after the expiry before, up to and on this one, in dollars. Hover over an amount for its dates.",
  cumulative: "All your dividends going ex after the snap's day, up to and on this expiry. In dollars as paid, not discounted.",
  implied: "What the call and put prices at this expiry say on their own. Full freedom: no dividend dates, no dividend amounts and no repo are imposed, "
    + "so each expiry has whatever forward its own options need.\nYour dividends are used only to take early exercise out of American prices, so it can move a little when you change them.",
  mine: "The forward from the dividends and the one repo on your sliders. Contribute saves those.",
  impliedPct: "Implied forward ÷ the stock price stored with the snap.",
  minePct: "Your forward ÷ the stock price stored with the snap.",
  quotes: "How closely the quotes pin Implied down: half the range that all the call and put bids and asks allow, in bps of spot. A miss smaller than this could just as well be 0.",
  miss: "In bps of spot: (this forward − Implied) ÷ spot. Amber is more than Quotes ±; grey is within it.",
  forwardsMiss: "Here Implied is worked out with this curve's own dividends, so it can differ a little from the Implied column.",
  gap: "How far apart call and put vols are at the money under your forward, in vol points. A call and a put at the same strike should have the same vol; a forward that's off splits them:\n"
    + "(Implied − Yours) ÷ (0.4 × forward × √T)\n"
    + "+  calls above puts: your forward is too low, so dividends are too big or repo too low\n−  puts above calls: your forward is too high\n0  they agree",
  exDate: "The ex-date, and where it comes from: announced, LSEG's date, or rolled from last year's. Dividends you add yourself say so.",
  amount: "Per share, in dollars. Type it or drag it; the marks on the slider are LSEG's amount and 2 Forwards'.",
  date: "The ex-date that's used. Drag it across an expiry (the marks) to move the dividend to the other side of it.",
};
