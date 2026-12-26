// Load on the platform through the gateway: two tenants, mostly reads and a few buys, in three phases.
// What it needs and how to run it: README "Load test".
import { fail, sleep } from "k6";
import encoding from "k6/encoding";
import exec from "k6/execution";
import http from "k6/http";

// The gateway limits each client address, and every virtual user here shares one: trading allows 10 requests a
// second (README "Load test").
const vus = Number(__ENV.VUS || 10);
// One iteration in this many buys 1 credit; 0 buys nothing.
const buyEvery = Number(__ENV.BUY_EVERY || 50);
const baseUrl = (__ENV.BASE_URL || "").replace(/\/+$/, "");
// The ramps, the hold and the time k6 gives the last iterations.
const runSeconds = 7 * 60 + 30;

const routes = ["market_list", "market_detail", "portfolio", "quote", "buy"];
const thresholds = {
  http_req_failed: ["rate<0.01"],
  http_req_duration: ["p(95)<500"],
};
for (const route of routes) {
  // Always true: naming the tag here makes the summary show the route by itself.
  thresholds[`http_req_duration{route:${route}}`] = ["max>=0"];
}

export const options = {
  stages: [
    { duration: "1m", target: vus },
    { duration: "5m", target: vus },
    { duration: "1m", target: 0 },
  ],
  thresholds,
};

// Read from the environment in each virtual user, not passed on by setup(): k6 puts setup data into its summary data.
const tenants = ["A", "B"].map((name) => ({
  name,
  token: __ENV[`TENANT_${name}_TOKEN`],
  market: __ENV[`TENANT_${name}_MARKET`],
}));

function params(tenant, route, headers) {
  return {
    headers: { Authorization: `Bearer ${tenant.token}`, ...headers },
    // "name" keeps the market ids out of the metric names.
    tags: { route, name: route },
  };
}

const listMarkets = (tenant) =>
  http.get(`${baseUrl}/v1/market-data/markets?status=open`, params(tenant, "market_list"));
const getMarket = (tenant) =>
  http.get(`${baseUrl}/v1/market-data/markets/${tenant.market}`, params(tenant, "market_detail"));
const getPortfolio = (tenant) => http.get(`${baseUrl}/v1/trading/portfolio`, params(tenant, "portfolio"));
const getQuote = (tenant) =>
  http.get(`${baseUrl}/v1/trading/quote?marketId=${tenant.market}&side=YES&amount=1`, params(tenant, "quote"));

function claimsOf(tenant) {
  try {
    return JSON.parse(encoding.b64decode(tenant.token.split(".")[1], "rawurl", "s"));
  } catch {
    // The error of the parser would quote the token's content.
    return fail(`TENANT_${tenant.name}_TOKEN is not a JWT`);
  }
}

function expect200(response, tenant, what) {
  if (response.status === 200) return response.json();
  let code = response.error || "no problem code";
  try {
    code = response.json("code") || code;
  } catch {
    // Not a JSON answer, such as the gateway's own 401.
  }
  return fail(`tenant ${tenant.name}: ${what} answered ${response.status} (${code})`);
}

// A wrong set-up stops the run here, before any load, instead of showing up as failed requests.
export function setup() {
  if (!baseUrl) fail("BASE_URL is not set");
  if (!Number.isInteger(vus) || vus < 2) fail("VUS must be a whole number of at least 2, one user per tenant");
  if (!Number.isInteger(buyEvery) || buyEvery < 0) fail("BUY_EVERY must be a whole number, 0 for no buys");

  const organizations = tenants.map((tenant) => {
    for (const key of ["token", "market"]) {
      if (!tenant[key]) fail(`TENANT_${tenant.name}_${key.toUpperCase()} is not set`);
    }
    const claims = claimsOf(tenant);
    const left = Math.floor(claims.exp - Date.now() / 1000);
    if (!(left >= runSeconds)) {
      fail(`TENANT_${tenant.name}_TOKEN expires in ${left} s, the run takes ${runSeconds} s (README "Load test")`);
    }
    const [alias, organization] = Object.entries(claims.organization || {})[0] || [];
    if (!alias) fail(`TENANT_${tenant.name}_TOKEN names no organization`);
    if (buyEvery > 0 && !(organization.groups || []).includes("/trader")) {
      fail(`TENANT_${tenant.name}_TOKEN is not a trader's: use one, or set BUY_EVERY=0`);
    }
    return alias;
  });
  if (organizations[0] === organizations[1]) fail("both tokens are of the same tenant");

  // Above the buys of a whole run, even if one tenant made all of them (about 90 iterations a user).
  const credits = buyEvery > 0 ? Math.ceil((vus * 90) / buyEvery) : 0;

  for (const tenant of tenants) {
    expect200(listMarkets(tenant), tenant, "the market list");
    const market = expect200(getMarket(tenant), tenant, "the market");
    if (market.status !== "open" || Date.parse(market.closeTime) < Date.now() + runSeconds * 1000) {
      fail(`tenant ${tenant.name}: the market is not open for the whole run`);
    }
    const portfolio = expect200(getPortfolio(tenant), tenant, "the portfolio");
    if (portfolio.balanceMicro < credits * 1e6) {
      fail(`tenant ${tenant.name}: the trader needs ${credits} credits for the buys`);
    }
    // Also shows that the market is funded and has offers to fill a buy.
    expect200(getQuote(tenant), tenant, "the quote");
  }
  return { runId: Date.now() };
}

// One user looks around: the list, one market, the portfolio, a quote, and now and then buys. The pauses keep a
// user near one request a second.
export default function ({ runId }) {
  const tenant = tenants[exec.vu.idInTest % tenants.length];
  listMarkets(tenant);
  sleep(1);
  getMarket(tenant);
  sleep(1);
  getPortfolio(tenant);
  sleep(1);
  getQuote(tenant);
  sleep(1);
  if (buyEvery > 0 && exec.scenario.iterationInTest % buyEvery === 0) {
    http.post(
      `${baseUrl}/v1/trading/orders`,
      JSON.stringify({ marketId: tenant.market, side: "YES", amount: 1 }),
      params(tenant, "buy", {
        "Content-Type": "application/json",
        // A new key each time, or trading would answer with the earlier order and buy nothing.
        "Idempotency-Key": `load-${runId}-${exec.vu.idInTest}-${exec.vu.iterationInScenario}`,
      }),
    );
  }
}
