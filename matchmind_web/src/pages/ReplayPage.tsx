import { clubName } from '../footballNames';
import { tr } from '../i18n';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, get } from '../api/client';
import { MODEL_ID } from '../api/contracts';
import type { Actual, Catalog, CatalogContext, Explanations, Fixture, Inputs, Model, Replay, Responses } from '../api/display-contracts';
import { AsyncState } from '../components/AsyncState';
import type { LoadState } from '../components/AsyncState';
import { EvidenceNotice } from '../components/EvidenceNotice';
import { ExplanationPanel, ModelMetadata } from '../components/ExplanationPanel';
import { FixtureCatalog, formatDate } from '../components/FixtureCatalog';
import type { Filters } from '../components/FixtureCatalog';
import { InputPanel } from '../components/InputPanel';
import { OutcomeReveal } from '../components/OutcomeReveal';
import { PredictionMarkets } from '../components/PredictionMarkets';

type Resource = 'replay' | 'inputs' | 'explanations' | 'model';
type Resources = { [K in Resource]: LoadState<Responses[K]> };
type Selection = CatalogContext & {fixture: Fixture};
const initialResources: Resources = { replay: {status: 'idle'}, inputs: {status: 'idle'}, explanations: {status: 'idle'}, model: {status: 'idle'} };
const replayIds: Record<string, string> = { 'syn-001': 'syn-replay-001', 'syn-002': 'syn-replay-002', 'syn-003': 'syn-replay-003', 'syn-004': 'syn-replay-004' };
export function ReplayPage() {
  const [catalog, setCatalog] = useState<LoadState<Catalog>>({status: 'loading'});
  const [selection, setSelection] = useState<Selection | null>(null);
  const selected = selection?.fixture ?? null;
  const [resources, setResources] = useState<Resources>(initialResources);
  const [actual, setActual] = useState<LoadState<Actual>>({status: 'idle'});
  const [loadingMore, setLoadingMore] = useState(false);
  const [catalogChanged, setCatalogChanged] = useState(false);
  const catalogVersion = useRef(0); const generation = useRef(0);
  const controllers = useRef<Partial<Record<Resource | 'catalog' | 'actual', AbortController>>>({});
  const tokens = useRef<Partial<Record<Resource | 'actual', number>>>({});
  const heading = useRef<HTMLHeadingElement>(null); const focusOnSelect = useRef(false);
  const filterValues = useRef<Filters>({season: '', team: '', dateFrom: '', dateTo: ''});
  const currentCatalog = useRef<Catalog | null>(null);
  const knownTeams = useRef<Record<string, string>>({});
  const clearSelection = useCallback(() => {
    generation.current++; Object.entries(controllers.current).forEach(([key, controller]) => { if (key !== 'catalog') controller?.abort(); });
    setSelection(null); setResources(initialResources); setActual({status: 'idle'});
  }, []);
  const handleError = useCallback((error: unknown) => {
    const safe = error instanceof ApiError ? error : new ApiError('REQUEST_FAILED', 500, false);
    if (safe.status === 409) { currentCatalog.current = null; setCatalogChanged(true); clearSelection(); }
    return safe;
  }, [clearSelection]);
  const loadCatalog = useCallback(async (filters = filterValues.current, cursor?: string) => {
    const previousPage = cursor ? currentCatalog.current : null;
    const version = ++catalogVersion.current; controllers.current.catalog?.abort(); const controller = new AbortController(); controllers.current.catalog = controller;
    clearSelection(); currentCatalog.current = null; setCatalogChanged(false); filterValues.current = filters;
    setLoadingMore(Boolean(previousPage));
    if (!previousPage) setCatalog({status: 'loading'});
    const query: Record<string, string> = {limit: '20'};
    if (filters.season) query.season = filters.season; if (filters.dateFrom) query.date_from = filters.dateFrom; if (filters.dateTo) query.date_to = filters.dateTo;
    if (filters.team) {
      query.team_id = knownTeams.current[filters.team.toLowerCase()] ?? filters.team;
    }
    if (cursor) query.cursor = cursor;
    try {
      if (cursor && !previousPage) throw new ApiError('INVALID_CATALOG_CONTEXT', 500, false);
      const context = previousPage ? {catalog_id: previousPage.catalog_id, catalog_revision: previousPage.catalog_revision, evidence_mode: previousPage.evidence_mode, ...('synthetic_authored' in previousPage ? {synthetic_authored: previousPage.synthetic_authored} : {})} : {};
      const data = await get('catalog', 'fixtures', controller.signal, context, query);
      if (!controller.signal.aborted && version === catalogVersion.current) {
        if (previousPage && previousPage.schema_version !== data.schema_version) throw new ApiError('INVALID_RESPONSE', 500, false);
        const items = previousPage ? [...previousPage.items, ...data.items] : data.items;
        if (new Set(items.map(fixture => fixture.fixture_key)).size !== items.length) throw new ApiError('INVALID_RESPONSE', 500, false);
        if ('facets' in data) {
          if (previousPage && (!('facets' in previousPage) || data.total !== previousPage.total || data.manifest_sha256 !== previousPage.manifest_sha256 || JSON.stringify(data.facets) !== JSON.stringify(previousPage.facets) || JSON.stringify(data.administration) !== JSON.stringify(previousPage.administration))) throw new ApiError('INVALID_RESPONSE', 500, false);
          const savedItems = items.filter(f => 'replay_record_id' in f);
          if (new Set(savedItems.map(f => f.replay_record_id)).size !== savedItems.length || new Set(savedItems.map(f => f.input_snapshot_id)).size !== savedItems.length || items.length > data.total || (data.next_cursor === null && items.length !== data.total) || (data.next_cursor !== null && (data.items.length === 0 || data.next_cursor === cursor || items.length === data.total))) throw new ApiError('INVALID_RESPONSE', 500, false);
        }
        data.items.forEach(f => { knownTeams.current[f.home_team_name.toLowerCase()] = f.identity.home_team_id; knownTeams.current[f.away_team_name.toLowerCase()] = f.identity.away_team_id; });
        const next: Catalog = data.schema_version === 'saved-replay-catalog-v1'
          ? {...data, items: previousPage?.schema_version === 'saved-replay-catalog-v1' ? [...previousPage.items, ...data.items] : data.items}
          : {...data, items: previousPage?.schema_version === 'replay-catalog-v1' ? [...previousPage.items, ...data.items] : data.items};
        currentCatalog.current = next; setCatalog({status: 'success', data: next});
      }
    }
    catch (error) { if (!controller.signal.aborted && version === catalogVersion.current) setCatalog({status: 'error', error: handleError(error)}); }
    finally { if (version === catalogVersion.current && !controller.signal.aborted) setLoadingMore(false); }
  }, [clearSelection, handleError]);
  const loadResource = useCallback(async <K extends Resource>(kind: K, captured: Selection, version: number) => {
    const {fixture, catalog_id, catalog_revision, evidence_mode, synthetic_authored} = captured;
    controllers.current[kind]?.abort(); const controller = new AbortController(); controllers.current[kind] = controller; const token = (tokens.current[kind] ?? 0) + 1; tokens.current[kind] = token;
    setResources(old => ({...old, [kind]: {status: 'loading'}})); const recordId = 'replay_record_id' in fixture ? fixture.replay_record_id : replayIds[fixture.fixture_key];
    const modelId = 'model_version_id' in fixture ? fixture.model_version_id : MODEL_ID;
    const path = kind === 'model' ? `model-versions/${modelId}` : kind === 'explanations' ? `replay-records/${recordId}/explanations` : `fixtures/${fixture.fixture_key}/${kind}`;
    const association = {catalog_id, catalog_revision, evidence_mode, ...(synthetic_authored === undefined ? {} : {synthetic_authored}), ...(kind === 'model' ? {model_version_id: modelId} : kind === 'explanations' ? {replay_record_id: recordId} : {fixture_key: fixture.fixture_key, replay_record_id: recordId, match_date: fixture.match_date, ...('input_snapshot_id' in fixture ? {input_snapshot_id: fixture.input_snapshot_id, ...(kind === 'replay' ? {model_version_id: modelId} : {})} : {})})};
    try { const data = await get(kind, path, controller.signal, association, kind === 'replay' || kind === 'inputs' ? {replay_record_id: recordId} : {}); if (!controller.signal.aborted && version === generation.current && tokens.current[kind] === token) setResources(old => ({...old, [kind]: {status: 'success', data}})); }
    catch (error) { if (!controller.signal.aborted && version === generation.current && tokens.current[kind] === token) { const safe = handleError(error); if (safe.status !== 409) setResources(old => ({...old, [kind]: {status: 'error', error: safe}})); } }
  }, [handleError]);
  useEffect(() => { const activeControllers = controllers.current; void loadCatalog(); return () => { Object.values(activeControllers).forEach(c => c?.abort()); }; }, [loadCatalog]);
  useEffect(() => {
    if (!selection) return;
    const version = generation.current;
    for (const kind of ['replay', 'inputs', 'explanations', 'model'] as Resource[]) void loadResource(kind, selection, version);
    if (focusOnSelect.current) { heading.current?.focus(); focusOnSelect.current = false; }
  }, [selection, loadResource]);
  function select(fixture: Fixture) {
    const catalog = currentCatalog.current;
    if (catalogChanged || !catalog) return;
    if (selected?.fixture_key === fixture.fixture_key) { heading.current?.focus(); return; }
    generation.current++; Object.entries(controllers.current).forEach(([key, c]) => { if (key !== 'catalog') c?.abort(); });
    setActual({status: 'idle'}); setResources(initialResources); focusOnSelect.current = true;
    setSelection({fixture, catalog_id: catalog.catalog_id, catalog_revision: catalog.catalog_revision, evidence_mode: catalog.evidence_mode, ...('synthetic_authored' in catalog ? {synthetic_authored: catalog.synthetic_authored} : {})});
  }
  async function reveal() {
    if (!selection) return;
    const {fixture, catalog_id, catalog_revision, evidence_mode, synthetic_authored} = selection; const version = generation.current; controllers.current.actual?.abort(); const controller = new AbortController(); controllers.current.actual = controller; const token = (tokens.current.actual ?? 0) + 1; tokens.current.actual = token;
    setActual({status: 'loading'});
    try { const data = await get('actual', `fixtures/${fixture.fixture_key}/actual-result`, controller.signal, {catalog_id, catalog_revision, evidence_mode, ...(synthetic_authored === undefined ? {} : {synthetic_authored}), fixture_key: fixture.fixture_key, match_date: fixture.match_date}); if (!controller.signal.aborted && version === generation.current && token === tokens.current.actual) setActual({status: 'success', data}); }
    catch (error) { if (!controller.signal.aborted && version === generation.current && token === tokens.current.actual) { const safe = handleError(error); if (safe.status !== 409) setActual({status: 'error', error: safe}); } }
  }
  const retry = (kind: Resource) => { if (selection) void loadResource(kind, selection, generation.current); };
  const replay = resources.replay.status === 'success' ? resources.replay.data : undefined;
  const validatedInputs: LoadState<Inputs> = resources.inputs.status === 'success' && replay && resources.inputs.data.input_snapshot_id !== replay.input_snapshot_id ? {status: 'error', error: new ApiError('INPUT_ASSOCIATION_MISMATCH', 500, false)} : resources.inputs;
  function backToMatches() {
    const key = selected?.fixture_key;
    clearSelection();
    requestAnimationFrame(() => document.getElementById('match-' + key)?.focus());
  }

  return <>
    <div className="workspace" data-testid="replay-workspace">
      {catalogChanged && <div className="catalog-conflict" role="alert"><h2>{tr("The catalog changed")}</h2><p>{tr("Refresh the catalog before selecting another match. Previously revealed content has been cleared.")}</p><button className="button" onClick={() => { void loadCatalog(); }}>{tr("Refresh catalog and continue")}</button></div>}
      {selected ? <>
        <header className="match-header">
          <button className="text-button back-link" onClick={backToMatches}>{tr("← Back to matches")}</button>
          <p className="league-label">{tr("Historical replay")}</p>
          <h1 id="match-workspace" tabIndex={-1} ref={heading}>{clubName(selected.home_team_name)} <span className="heading-versus">vs</span> {clubName(selected.away_team_name)}</h1>
          <p className="match-date">{selected.identity.season} · {formatDate(selected.match_date)} {tr("· Source date only · Kickoff unknown")}</p>
        </header>
        <EvidenceNotice replay={replay} catalog={catalog.status === 'success' ? catalog.data : undefined}/>
        <div className="replay-columns">
          <div>
            <div data-testid="replay-status">
              <AsyncState<Replay> state={resources.replay} label="Replay" retry={() => retry('replay')}>{data => <>
                <PredictionMarkets replay={data}/>
                {data.warnings.length > 0 && <p className="saved-warnings small">{tr("Saved warnings:")} {data.warnings.join(' · ')}</p>}
              </>}</AsyncState>
            </div>
            <OutcomeReveal state={actual} fixture={selected} reveal={() => { void reveal(); }} hide={() => setActual({status: 'idle'})}/>
            <AsyncState<Explanations> state={resources.explanations} label="Explanations" retry={() => retry('explanations')}>
              {data => <ExplanationPanel explanations={data}/>}
            </AsyncState>
            <AsyncState<Model> state={resources.model} label="Model metadata" retry={() => retry('model')}>
              {data => <ModelMetadata model={data}/>}
            </AsyncState>
          </div>
          <div>
            <AsyncState<Inputs> state={validatedInputs} label="Inputs" retry={() => retry('inputs')}>
              {data => <InputPanel inputs={data}/>}
            </AsyncState>
          </div>
        </div>
      </> : null}
    </div>
    <FixtureCatalog state={catalog} selectedKey={selected?.fixture_key ?? null} select={select} reload={() => { void loadCatalog(); }} filter={filters => { void loadCatalog(filters); }} more={cursor => { void loadCatalog(filterValues.current, cursor); }} blocked={catalogChanged} loadingMore={loadingMore}/>
    {!selected && catalog.status === 'success' && <EvidenceNotice catalog={catalog.data}/>}
  </>;
}
