import assert from 'node:assert/strict'
import test from 'node:test'
import { fixture, flush } from '../../test-utils/vueFixture.ts'

test('portable tree subscribes once, catches up on visibility and cancels on close', async t => {
  const f = fixture(t)
  const calls: Array<{ cursor?: string; signal: AbortSignal; resolve: (value: object) => void }> = []
  const workspaceAction = (_kb: string, action: string, args: { cursor?: string }, signal: AbortSignal) => {
    assert.equal(action, 'status')
    return new Promise(resolve => calls.push({ cursor: args.cursor, signal, resolve }))
  }
  let changes = 0
  let activity = 0
  const page = f.component(new URL('./components/PortableFileTree.vue', import.meta.url), {
    '../workspace': { workspaceAction },
    'tdesign-vue-next': { MessagePlugin: {} },
  }, {
    kb: 'kb', title: 'Reports', selected: '', collapsed: false, canEdit: true, accept: '',
    onChanged: () => changes++, onActivity: () => activity++,
  })
  const snapshot = { revision: 'a', files: [], dirs: [], cursor: '0', root: '', last: 0, issue: '', pending: 0 }
  const complete = async (i: number, data: object) => {
    calls[i].resolve(data)
    await flush()
    t.mock.timers.tick(0)
    await flush()
  }
  assert.equal(calls[0].cursor, undefined)
  await complete(0, snapshot)
  assert.equal(calls[1].cursor, '0')
  await complete(1, { ...snapshot, cursor: '1' })
  assert.equal(activity, 1)
  assert.equal(changes, 0)
  t.mock.timers.tick(8000)
  assert.equal(calls.length, 3)
  f.document.hidden = true
  f.document.dispatchEvent(new Event('visibilitychange'))
  assert.equal(calls[2].signal.aborted, true)
  f.document.hidden = false
  f.document.dispatchEvent(new Event('visibilitychange'))
  assert.equal(calls[3].cursor, undefined)
  await complete(3, { ...snapshot, revision: 'b', cursor: '2' })
  assert.equal(changes, 1)
  await complete(2, snapshot)
  assert.equal(changes, 1)
  assert.equal(calls.length, 5)
  page.close()
  assert.equal(calls[4].signal.aborted, true)
})
