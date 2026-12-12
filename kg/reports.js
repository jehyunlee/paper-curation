/* Report UI uses the existing AI4S research API through the local KG bridge.
 * No report engine, credentials, corpus, or style guides are duplicated here. */
(() => {
  'use strict';
  const $ = (selector) => document.querySelector(selector);
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  async function postJSON(url, body, signal) {
    const response = await fetch(url, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body), signal: signal || AbortSignal.timeout(30000),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || staleServer(response.status) || `서버 오류 (${response.status})`);
    return data;
  }
  // ── deep research ─────────────────────────────────────────────────────────
  const DEPTH_LABELS = { quick: '얕게', standard: '중간', deep: '깊게' };
  let researchTimer = null;
  let researchJobs = [];
  let researchReports = [];
  let researchRefreshing = false;
  let researchLoaded = false;
  let researchConnected = false;
  let researchStarting = false;
  let reportsKnown = false;
  const acceptedResearchJobs = new Map();
  const deletingJobs = new Set();
  const deletedJobs = new Set();
  const jobDeleteErrors = new Map();
  const approvingReports = new Set();
  const reportReviewMessages = new Map();

  function reportGraphStatus(g) {
    if (!g || g.state === 'none') return '';
    if (g.running) {
      const step = { queued: '시작 대기', waiting: '다른 작업 완료 대기', classify: '발행처 분류',
        fetch: '수정된 참고문헌의 원문 수집', extract: '개체·관계 추출', resolve: '그래프 구성' }[g.step] || '처리 중';
      return `<div class="meta">AI4S 그래프 반영 중 · ${esc(step)}</div>`;
    }
    const summary = `웹 출처 ${esc(g.total ?? g.urls?.length ?? 0)}건 · 반영 ${esc(g.included || 0)} · 제외 ${esc(g.excluded || 0)} · 실패 ${esc(g.failed || 0)}`;
    const problems = (g.sources || []).filter((s) => s.state !== 'included');
    return `<div class="meta">${g.state === 'done' ? 'AI4S 그래프 반영 완료' : 'AI4S 그래프 반영 실패'} · ${summary}</div>`
      + (g.error ? `<div class="warn">${esc(g.error)}</div>` : '')
      + (problems.length ? `<details><summary>제외·실패 출처 확인</summary><ul>${problems.map((s) =>
        `<li>${esc(s.title)} — ${esc(s.detail)}</li>`).join('')}</ul></details>` : '');
  }

  function renderJobs(jobs) {
    if (jobs.some(j => !j || typeof j.id !== 'string' || !['running', 'done', 'failed'].includes(j.state))) {
      throw new Error('작업 상태 응답이 올바르지 않습니다.');
    }
    const open = jobs.filter((j) => j.state !== 'done' && !deletedJobs.has(j.id));
    $('#rjobs').innerHTML = open.length ? open.map((j) => `<li>`
      + `<span class="state ${j.state}">${j.state === 'running' ? '진행 중' : '실패'}</span>`
      + `<span class="q">${esc(j.question)}</span>`
      + `<div class="meta">${esc(String(j.started || '').replace('T', ' '))} · ${esc(DEPTH_LABELS[j.depth] || j.depth || '')}`
        + `${j.web ? ' · 웹 포함' : ''}${j.generate_images ? ' · Paper Banana 그림 생성' : ''}</div><pre>${esc(j.log)}</pre>`
      + (j.state === 'failed' ? `<button type="button" data-delete-job="${esc(j.id)}"`
        + ` title="목록에서 숨깁니다. 작업 로그는 보존됩니다."${deletingJobs.has(j.id) ? ' disabled' : ''}>`
        + `${deletingJobs.has(j.id) ? '삭제 중…' : '실패 기록 삭제'}</button>`
        + `<div class="warn" role="status">${esc(jobDeleteErrors.get(j.id) || '')}</div>` : '')
      + '</li>').join('')
      : '<li class="meta">없음</li>';
    researchJobs = jobs;
    $('#rjobsCount').textContent = `${open.length}건`;
    const running = open.filter((j) => j.state === 'running').length;
    $('#researchActivity').hidden = !running;
    $('#researchActivity').textContent = `진행 ${running}`;
    $('#rjobs').querySelectorAll('[data-delete-job]').forEach((button) => {
      button.addEventListener('click', () => deleteFailedJob(button.dataset.deleteJob));
    });
    return open.some((j) => j.state === 'running');
  }

  async function deleteFailedJob(id) {
    if (deletingJobs.has(id) || deletedJobs.has(id)
        || !researchJobs.some((j) => j.id === id && j.state === 'failed')) return;
    deletingJobs.add(id);
    jobDeleteErrors.delete(id);
    renderJobs(researchJobs);
    try {
      await postJSON('/api/research/delete', {id});
      deletedJobs.add(id);
      renderJobs(researchJobs);
      await refreshResearch();
    } catch (error) {
      if (deletedJobs.has(id)) $('#rmsg').textContent = '실패 기록을 삭제했습니다. 목록을 다시 불러오지 못했습니다.';
      else jobDeleteErrors.set(id, error.message || '실패 기록을 삭제하지 못했습니다. 다시 시도해 주세요.');
    } finally {
      deletingJobs.delete(id);
      renderJobs(researchJobs);
    }
  }

  function reviewBadge(r) {
    return r.review.approved_at
      ? `<span class="state done">검토 완료 ${esc(r.review.approved_at.replace('T', ' ').slice(0, 16))}</span>`
      : `<span class="state draft">검토 전 · 확인 필요 ${esc(r.review.items)}건</span>`;
  }

  function renderReports(reports) {
    const errors = [];
    const expanded = new Set(Array.from($('#rreports').querySelectorAll('li[data-report]')).flatMap(li =>
      Array.from(li.querySelectorAll('details')).flatMap((detail, i) => detail.open ? [`${li.dataset.report}:${i}`] : [])));
    $('#rreportsCount').textContent = `${reports.length}건`;
    $('#rreports').innerHTML = reports.length ? reports.map((r) => {
      try {
        if (r._statusUnavailable) throw new Error('보고서 상태를 읽지 못했습니다.');
        const dir = encodeURIComponent(r.dir);
        const busy = approvingReports.has(r.dir);
        const disabled = busy || !reportsKnown ? ' disabled' : '';
        return `<li data-report="${esc(r.dir)}">${reviewBadge(r)}<div class="t">${esc(r.title)}</div><div class="q">${esc(r.question)}</div>`
          + `<div class="meta">${esc(r.date)} · ${esc(DEPTH_LABELS[r.depth] || r.depth)}${r.web ? ' · 웹 포함' : ''}`
          + ` · 본문 약 ${esc(r.pages.body)}쪽 + 붙임 ${esc(r.pages.references)}쪽 · 참고자료 ${esc(r.references)}건`
          + ` · ${Math.round(r.seconds / 60)}분</div>`
          + (r.figures?.count ? `<div class="meta">그림 ${esc(r.figures.count)}개`
            + `${r.figures.generated ? ` · AI 생성 도식 ${esc(r.figures.generated)}개` : ''}</div>` : '')
          + (r.figures?.warnings ? `<div class="warn">${r.figures.count
            ? '그림 후보 수집·선택 과정에서 일부 문제가 있었습니다.'
            : '삽입된 그림이 없습니다. 그림 후보 수집·선택 과정에서 일부 문제가 있었습니다.'}`
            + `${r.figures.warning_details?.length
              ? `<details><summary>사유 보기</summary>${r.figures.warning_details.map((w) => esc(w)).join('<br>')}</details>`
              : ' 작업 로그에 사유가 남아 있습니다.'}</div>` : '')
          + reportGraphStatus(r.graph)
          + (!r.review.approved_at ? '<div class="meta">생성 폴더의 같은 이름 HWPX를 수정하고, 첫 페이지 제목 아래의 ‘검토 전’ 안내를 지워 저장한 뒤 검토 완료를 누르세요.</div>' : '')
          + (reportReviewMessages.has(r.dir)
            ? `<div class="warn" role="status">${esc(reportReviewMessages.get(r.dir))}</div>` : '')
          + `<div class="report-links"><a href="/reports?dir=${dir}&kind=hwpx">HWPX 내려받기</a>`
          + `<a href="/reports?dir=${dir}&kind=md" target="_blank" rel="noopener">Markdown·검토 목록 보기</a>`
          + (!r.review.approved_at
            ? `<button type="button" class="approve" data-dir="${esc(r.dir)}"${disabled}>${busy ? '수정본 확인 중…' : '검토 완료'}</button>`
            : r.graph?.running ? ''
            : !r.graph || r.graph.state === 'none'
              ? `<button type="button" class="approve" data-retry="1" data-dir="${esc(r.dir)}"${disabled}>인용 출처 그래프 반영</button>`
              : r.graph.state === 'failed' || r.graph.excluded
                ? `<button type="button" class="approve" data-retry="1" data-dir="${esc(r.dir)}"${disabled}>그래프 변환 다시 시도</button>` : '')
          + '</div></li>';
      } catch (error) {
        errors.push({section: 'reports', dir: r?.dir, message: error.message});
        return `<li><div class="t">${esc(r?.title || r?.dir || '보고서')}</div>`
          + '<div class="warn">보고서 정보를 표시하지 못했습니다. 자동으로 다시 확인합니다.</div></li>';
      }
    }).join('') : '<li class="meta">아직 없습니다.</li>';
    $('#rreports').querySelectorAll('li[data-report]').forEach(li => {
      li.querySelectorAll('details').forEach((detail, i) => { detail.open = expanded.has(`${li.dataset.report}:${i}`); });
    });
    return errors;
  }

  async function approveReport(button) {
    const dir = button.dataset.dir;
    if (approvingReports.has(dir) || !reportsKnown) return;
    const retry = Boolean(button.dataset.retry);
    approvingReports.add(dir);
    reportReviewMessages.set(dir, retry ? '그래프 변환을 요청하고 있습니다…' : '생성 폴더의 수정본을 확인하고 있습니다…');
    button.disabled = true;
    renderReports(researchReports);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      const result = await postJSON('/api/research/approve', {dir, retry_graph: retry}, controller.signal);
      reportReviewMessages.set(dir, retry ? '그래프 변환 요청을 처리했습니다.'
        : result.revision ? '수정본의 본문·참고문헌을 반영하고 검토 완료로 저장했습니다.' : '검토 완료 상태를 확인했습니다.');
      await refreshResearch();
    } catch (error) {
      reportReviewMessages.set(dir, error.name === 'AbortError'
        ? '응답이 늦어 처리 결과를 확인하지 못했습니다. 목록의 검토 상태를 확인한 뒤 다시 시도해 주세요.'
        : error.message || '검토 완료 요청 결과를 확인하지 못했습니다.');
    } finally {
      clearTimeout(timer);
      approvingReports.delete(dir);
      button.disabled = false;
      renderReports(researchReports);
    }
  }

  function staleServer(status) {
    return [404, 405, 501].includes(status)
      ? '보고서 연결 기능이 없는 서버입니다. Paper Curation KG 실행 창을 종료한 뒤 바탕화면 바로가기로 다시 실행하세요.' : '';
  }

  async function refreshResearch() {
    if (researchRefreshing) return;
    researchRefreshing = true;
    $('#researchRefresh').disabled = true;
    clearTimeout(researchTimer);
    const errors = [];
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    if (!researchLoaded) $('#rstatus').textContent = '작업 상태를 확인하고 있습니다…';
    try {
      const resp = await fetch('/api/research', {signal: controller.signal});
      if (!resp.ok) {
        const problem = await resp.json().catch(() => ({}));
        throw new Error(problem.error || staleServer(resp.status) || `서버 응답 오류 (${resp.status})`);
      }
      const data = await resp.json();
      if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('상태 응답 형식이 올바르지 않습니다.');
      errors.push(...(Array.isArray(data.errors) ? data.errors : []).filter((e) => e && typeof e.message === 'string'));
      const sectionFailed = (section) => errors.some((e) => e.section === section && !e.dir);
      // A report or example failure must never hide a healthy running job.
      if (!sectionFailed('jobs')) {
        try {
          if (!Array.isArray(data.jobs)) throw new Error('작업 목록 응답이 올바르지 않습니다.');
          const jobs = [...data.jobs];
          for (const [id, job] of acceptedResearchJobs) {
            if (jobs.some((j) => j.id === id)) acceptedResearchJobs.delete(id);
            else jobs.unshift(job); // a GET started before the successful POST may be stale
          }
          renderJobs(jobs);
        } catch (error) { errors.push({section: 'jobs', message: error.message}); }
      }
      if (!sectionFailed('reports')) {
        try {
          if (!Array.isArray(data.reports)) throw new Error('보고서 목록 응답이 올바르지 않습니다.');
          const unavailable = new Set(errors.filter(e => e.section === 'reports' && e.dir).map(e => e.dir));
          const reports = data.reports.map(r => unavailable.has(r?.dir) ? {...r, _statusUnavailable: true} : r);
          for (const error of errors.filter((e) => e.section === 'reports' && e.dir)) {
            const previous = researchReports.find((r) => r.dir === error.dir);
            if (previous && !reports.some((r) => r.dir === error.dir)) reports.push({...previous, _statusUnavailable: true});
          }
          reportsKnown = true;
          errors.push(...renderReports(reports).filter((error) =>
            !errors.some((existing) => existing.section === 'reports' && existing.dir === error.dir)));
          researchReports = reports;
        } catch (error) { errors.push({section: 'reports', message: error.message}); }
      }
      if (!sectionFailed('examples')) {
        try { renderExamples(data.examples); }
        catch (error) { errors.push({section: 'examples', message: error.message}); }
      }
      researchConnected = !sectionFailed('jobs');
      researchLoaded = true;
    } catch (error) {
      researchConnected = false;
      errors.push({section: 'status', message: error.name === 'AbortError'
        ? '서버 응답이 늦어 상태 확인을 다시 시도합니다.' : error.message || '연결을 확인할 수 없습니다.'});
    } finally {
      clearTimeout(timeout);
      researchRefreshing = false;
      $('#researchRefresh').disabled = false;
      $('#rstart').disabled = researchStarting || !researchConnected;
      // Unknown review metadata must not expose a cached approval action.
      if (errors.some((e) => e.section === 'status' || (e.section === 'reports' && !e.dir))) {
        reportsKnown = false;
        $('#rreports').querySelectorAll('.approve').forEach((button) => { button.disabled = true; });
      }
      const labels = {jobs: '작업 상태', reports: '보고서 목록', examples: '작성 기준', status: '상태 조회'};
      const statusExpanded = $('#rstatus details')?.open;
      $('#rstatus').innerHTML = errors.length
        ? errors.filter(e => e.section === 'status').map(e => `<div class="warn">${esc(e.message)}</div>`).join('')
          + `<details${statusExpanded ? ' open' : ''}><summary class="warn">일부 상태 확인이 필요합니다 (${errors.length}건) · 사유 보기</summary>` + errors.map((e) => `<div class="warn">${esc(labels[e.section] || '상태 조회')}`
          + `${e.dir ? ` (${esc(e.dir)})` : ''}: ${esc(e.message)}</div>`).join('') + '</details>'
          + '<div>상태 조회 오류이며 작업 실패를 뜻하지 않습니다. 확인된 상태를 유지하며 자동으로 다시 확인합니다.</div>'
        : 'AI4S 연결됨 · 작업 상태를 4초마다 확인합니다.';
      // Poll while open, and keep tracking accepted jobs / graph conversion when closed.
      if ($('#research').open || researchJobs.some((j) => j.state === 'running')
          || researchReports.some((r) => r?.graph?.running)) {
        researchTimer = setTimeout(refreshResearch, 4000);
      }
    }
  }

  // The center's reports in data/report/example that set the standard.
  function renderExamples(ex) {
    const box = $('#rexamples');
    if (!ex) { box.textContent = '작성 기준 정보를 읽지 못했습니다.'; $('#rexampleSummary').textContent = '작성 기준 확인 필요'; return; }
    if (!Array.isArray(ex.examples) || !Array.isArray(ex.unreadable)
        || ex.examples.some((e) => !e) || ex.unreadable.some((e) => !e)) {
      throw new Error('작성 기준 응답이 올바르지 않습니다.');
    }
    const names = ex.examples.map((e) => e.name);
    $('#rexampleSummary').textContent = `예시 보고서 ${names.length}건 · ${ex.writing_guide?.status === 'ready' ? '저장된 작성 지침 적용' : '작성 지침 확인 필요'}`;
    box.textContent = names.length
      ? `품질 기준 보고서 ${names.length}건 (형식·내용 참고, 사실은 옮기지 않음): ${names.join(', ')}`
      : '품질 기준 보고서가 없습니다. data/report/example 에 센터 보고서(.hwpx)를 넣으면 형식·내용의 기준으로 삼습니다.';
    if (ex.writing_guide?.status === 'ready') {
      box.append(document.createTextNode(' · 저장된 작성 지침 적용'));
    } else if (['unreadable', 'too_large'].includes(ex.writing_guide?.status)) {
      const warning = document.createElement('span');
      warning.className = 'warn';
      warning.textContent = ex.writing_guide.status === 'too_large'
        ? ' · 작성 지침 읽기 실패: 길이 제한 초과'
        : ' · 작성 지침 읽기 실패';
      box.append(warning);
    }
    if (ex.unreadable.length) {
      const bad = document.createElement('span');
      bad.className = 'warn';
      bad.textContent = ` · 읽지 못한 파일: ${ex.unreadable.map((u) => `${u.name} (${u.why})`).join(', ')}`;
      box.append(bad);
    }
  }

  async function startResearch(ev) {
    ev.preventDefault();
    if ($('#rstart').disabled) return;
    const question = $('#rq').value.trim();
    if (!question) return;
    researchStarting = true;
    $('#rstart').disabled = true;
    $('#rmsg').textContent = '보고서 작성 요청을 보내고 있습니다…';
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    try {
      const resp = await fetch('/api/research', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({ question, depth: $('#rdepth').value, web: $('#rweb').checked,
          generate_images: $('#rimages').checked }),
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        $('#rmsg').textContent = body.error || staleServer(resp.status) || `시작하지 못했습니다 (${resp.status})`;
        return;
      }
      $('#rq').value = '';
      $('#rmsg').textContent = '보고서 작성 요청을 접수했습니다. 창을 닫아도 작업은 계속됩니다.';
      if (body && typeof body.id === 'string') {
        acceptedResearchJobs.set(body.id, body);
        renderJobs([body, ...researchJobs.filter((j) => j.id !== body.id)]);
      }
      await refreshResearch();
    } catch (error) {
      $('#rmsg').textContent = '요청 결과를 확인하지 못했습니다. 중복 실행을 피하려면 작업 상태를 먼저 확인해 주세요.';
      await refreshResearch();
    } finally {
      clearTimeout(timeout);
      researchStarting = false;
      $('#rstart').disabled = !researchConnected;
    }
  }

  $('#researchOpen').addEventListener('click', () => {
    $('#research').showModal();
    refreshResearch();
  });
  $('#researchClose').addEventListener('click', () => $('#research').close());
  $('#research').addEventListener('close', () => {
    if (!researchJobs.some(j => j.state === 'running') && !researchReports.some(r => r?.graph?.running)) clearTimeout(researchTimer);
  });
  $('#researchRefresh').addEventListener('click', refreshResearch);
  $('#researchForm').addEventListener('submit', startResearch);
  $('#rreports').addEventListener('click', (event) => {
    const button = event.target.closest('button.approve');
    if (button && !button.disabled) approveReport(button);
  });
})();
