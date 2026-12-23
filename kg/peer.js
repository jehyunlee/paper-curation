/* The AI4S CLI can keep running after this tab closes. Only an explicit click starts it. */
(() => {
  'use strict';
  const button = document.querySelector('#peerStart');
  const status = document.querySelector('#peerStatus');
  const steps = {local_papers:'로컬 논문 반영', connect:'연결 확인', waiting:'다른 작업 완료 대기',
    reviews:'논문 리뷰와 색인 반영', export:'변경 사항 확인', merge:'AI4S 자료 병합',
    database:'그래프 데이터 반영', files:'보고서와 문서 전송', finish:'결과 확인'};
  const label = button.textContent;
  let timer, version, running = false, submitting = false, turn = 0;

  function completed(data) {
    const time = data.finished && new Date(data.finished);
    const when = time && !isNaN(time) ? time.toLocaleString('ko-KR', {
      month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit', hour12:false}) : '';
    const parts = ['마지막 동기화', when];
    const r = data.reviews;
    if (r?.state === 'skipped') {
      parts.push('논문 리뷰 동기화는 건너뛰었습니다.');
    } else if (r) {
      parts.push('리뷰 ' + r.total.toLocaleString('ko-KR') + '편',
        '맥미니로 ' + r.to_primary + '편', '맥북으로 ' + r.to_replica + '편');
      if (r.assets) {
        const moved = r.assets.to_primary + r.assets.to_replica;
        if (moved) parts.push('그림·텍스트 등 ' + moved + '개 전송');
        if (r.assets.conflicts) parts.push('보조파일 ' + r.assets.conflicts + '개 양쪽 보존');
      }
      if (r.deleted) parts.push('삭제 ' + r.deleted + '편');
      if (r.conflicts) parts.push('충돌 ' + r.conflicts + '건 확인 필요');
    } else {
      parts.push('리뷰 동기화 내역 없음');
    }
    return parts.filter(Boolean).join(' · ');
  }

  function show(data) {
    const active = data.state === 'queued' || data.state === 'running';
    const success = data.state === 'done';
    const failed = data.state === 'failed' || data.state === 'unavailable';
    const message = active ? '동기화 중 · ' + (data.reverse && data.step === 'waiting' ? '맥북 응답 대기' : steps[data.step] || '시작 준비')
      : success ? completed(data)
      : failed ? (data.state === 'failed' ? '동기화 실패 · ' : '') + data.error : '';
    status.hidden = !message;
    status.dataset.state = active ? 'running' : failed ? 'failed' : data.state;
    if (status.textContent !== message) status.textContent = message;
    button.textContent = active ? '동기화 중…' : label;
    button.disabled = active || data.state === 'unavailable';
    if (success && (running || (version !== undefined && version !== data.finished))) {
      // Reuse the snapshot guard: preserve active conversations, attachments, filters and drafts.
      window.dispatchEvent(new Event('kg:peer-synced'));
    }
    if (success || version === undefined) version = data.finished || null;
    running = active;
  }

  async function refresh(start = false) {
    if (submitting || (start && button.disabled)) return;
    clearTimeout(timer);
    const id = ++turn;
    if (start) {
      submitting = true;
      show({state:'queued'});
    }
    let delay = 60000;
    try {
      const response = await fetch('/api/kg/peer', {
        cache:'no-store', signal:AbortSignal.timeout(10000),
        ...(start ? {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'} : {})
      });
      const data = await response.json();
      if (id !== turn) return;
      if (!data.state || (!response.ok && ![409,503].includes(response.status))) throw Error();
      show(data);
      if (running) delay = 2500;
    } catch {
      if (id !== turn) return;
      // Never retry a POST whose outcome is unknown.
      button.disabled = true;
      button.textContent = label;
      status.hidden = false;
      status.dataset.state = 'failed';
      status.textContent = '동기화 상태를 확인할 수 없습니다. 잠시 뒤 다시 확인합니다.';
      delay = 10000;
    } finally {
      if (id === turn) {
        submitting = false;
        timer = setTimeout(() => refresh(), delay);
      }
    }
  }

  button.addEventListener('click', () => refresh(true));
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  refresh();
})();
