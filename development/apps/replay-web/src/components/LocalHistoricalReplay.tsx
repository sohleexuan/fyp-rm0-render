export function LocalHistoricalReplay() {
  return <section className="panel" aria-labelledby="local-historical-replay-heading">
    <p className="section-label">SEPARATE APPLICATION</p>
    <h2 id="local-historical-replay-heading">Historical replay runs separately.</h2>
    <p>This local read-only application does not serve the historical replay API routes.</p>
    <p>The separate synthetic historical replay uses authored demonstration data. It does not show the admitted B1 or legacy forecasts and does not generate new predictions.</p>
    <p><a href="http://127.0.0.1:5174/?view=replay">Open separate synthetic historical replay</a></p>
    <p className="small">Start that separate application with its documented launcher first. This link does not start a service. Its page will be unavailable while it is stopped.</p>
  </section>;
}
