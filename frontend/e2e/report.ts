// 결과표: E2E_OUT/index.html에 번호·화면 이름·결과·캡처 링크를 표로 쓴다. 비밀번호·세션 값은 쓰지 않는다.
import type { FullResult, Reporter, TestCase, TestResult } from '@playwright/test/reporter'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const OUT = process.env.E2E_OUT ?? '/tmp/e2e-out'

interface Row {
  number: string
  name: string
  status: string
  seconds: string
  errors: string[]
}

function escape(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

// 오류 문구에서 색 코드와 긴 호출 기록을 빼고 앞부분만 남긴다
function brief(message: string): string {
  // eslint-disable-next-line no-control-regex
  return message.replace(/\u001b\[[0-9;]*m/g, '').split('\n').slice(0, 12).join('\n').slice(0, 1200)
}

export default class TableReporter implements Reporter {
  private rows: Row[] = []

  onTestEnd(test: TestCase, result: TestResult): void {
    const [number, ...rest] = test.title.split(' ')
    this.rows.push({
      number,
      name: rest.join(' '),
      status: result.status === 'passed' ? '통과' : result.status === 'skipped' ? '건너뜀' : '실패',
      seconds: (result.duration / 1000).toFixed(1),
      errors: result.errors.map((e) => brief(e.message ?? String(e.value ?? ''))),
    })
  }

  onEnd(result: FullResult): void {
    mkdirSync(OUT, { recursive: true })
    const rows = [...this.rows].sort((a, b) => a.number.localeCompare(b.number))
    const passed = rows.filter((r) => r.status === '통과').length
    const failed = rows.filter((r) => r.status === '실패').length
    const body = rows
      .map(
        (r) =>
          `<tr class="${r.status === '통과' ? 'ok' : r.status === '실패' ? 'bad' : ''}"><td>${escape(r.number)}</td>` +
          `<td>${escape(r.name)}</td><td>${r.status}</td><td>${r.seconds}초</td>` +
          `<td><a href="${escape(r.number)}.png">캡처</a></td>` +
          `<td>${r.errors.map((e) => `<pre>${escape(e)}</pre>`).join('')}</td></tr>`,
      )
      .join('\n')
    const html = `<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>브라우저 자동 테스트 결과</title>
<style>body{font:14px/1.5 system-ui,"Malgun Gothic",sans-serif;margin:16px}table{border-collapse:collapse;width:100%}
th,td{border:1px solid #ccc;padding:4px 8px;vertical-align:top;text-align:left}tr.ok td:nth-child(3){color:#0a7a2f;font-weight:600}
tr.bad td:nth-child(3){color:#b42318;font-weight:600}pre{white-space:pre-wrap;margin:0 0 6px;font-size:12px}</style></head><body>
<h1>브라우저 자동 테스트 결과</h1>
<p>실행 번호 ${escape(process.env.E2E_RUN_ID ?? '')} · 가상 데이터 환경 · 전체 ${rows.length}개 · 통과 ${passed} · 실패 ${failed} · 끝난 상태 ${result.status}</p>
<p>캡처는 화면 번호와 같은 이름의 PNG 파일이다. 화면마다 콘솔 오류와 실패한 API 요청이 있으면 실패로 센다(일부러 낸 거부 응답은 제외).</p>
<table><thead><tr><th>번호</th><th>화면</th><th>결과</th><th>시간</th><th>캡처</th><th>실패 내용</th></tr></thead><tbody>
${body}
</tbody></table></body></html>`
    writeFileSync(join(OUT, 'index.html'), html)
    writeFileSync(
      join(OUT, 'results.json'),
      JSON.stringify({ run: process.env.E2E_RUN_ID, passed, failed, rows }, null, 1),
    )
  }
}
