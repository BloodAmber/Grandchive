const { chromium } = require('../tools/ui-test/node_modules/playwright-core')
const assert = require('node:assert/strict')
const origin = process.argv[2]
assert.equal(origin, 'http://127.0.0.1:28780')
assert(process.env.WK_CHROME, 'Set WK_CHROME to a compatible headless Chromium binary')

async function run() {
  const browser = await chromium.launch({
    executablePath: process.env.WK_CHROME, headless: true,
    args: ['--disable-crash-reporter', '--disable-breakpad', '--disable-logging'],
  })
  const errors = []
  try {
    const context = await browser.newContext({ locale: 'zh-CN', viewport: {width: 1440, height: 960} })
    await context.route('**/*', route => {
      const url = new URL(route.request().url())
      return url.origin === origin ? route.continue() : route.abort()
    })
    const page = await context.newPage()
    page.setDefaultTimeout(12000)
    page.on('pageerror', e => errors.push(e.message))
    page.on('response', r => {
      if (r.status() >= 400 && r.url().includes('/api/v1/')) errors.push([r.status(), new URL(r.url()).pathname])
    })
    const account = /用户信息|个人信息|成员管理|空间信息|退出登录|退出登陆|修改密码|账户|admin@weknora|test@example/
    const ready = async () => {
      await page.locator('.kb-list-container .header [data-guide="kb-list-create"]').waitFor()
      assert.equal(new URL(page.url()).pathname, '/platform/knowledge-bases')
      assert.equal(await page.locator('input[type=password],.user-email,.user-avatar,.user-notify').count(), 0)
      assert.doesNotMatch(await page.locator('body').innerText(), account)
    }
    try {
      await page.goto(origin)
      await ready()
      console.log('Fresh browser enters knowledge base directly')
      await page.evaluate(() => {
        localStorage.setItem('weknora:new-user-guide-done:v1','1')
        localStorage.setItem('weknora:assistant-entry-guide-done:v0.9.0','1')
        localStorage.setItem('weknora:contextual-guide-kb-list:v2','1')
        localStorage.setItem('weknora:contextual-guide-tenant-models:v1','1')
      })
      await page.reload()
      await ready()
      await page.locator('.portable-settings').click()
      const menu = page.locator('.user-dropdown')
      await menu.waitFor()
      assert.doesNotMatch(await menu.innerText(), account)
      await menu.getByText('模型管理', {exact: true}).click()
      await page.locator('.model-settings').waitFor()
      assert.doesNotMatch(await page.locator('.all-settings-overlay').innerText(), account)
      await page.locator('.model-settings [data-guide=settings-add-model]').first().waitFor()
      await page.goto(origin+'/platform/settings?section=userprofile')
      await page.locator('.general-settings').waitFor()
      assert.doesNotMatch(await page.locator('.all-settings-overlay').innerText(), account)
      // Unmount the app before clearing browser storage. Removing data while
      // the sidebar is still loading would cancel its in-flight session.
      await page.goto(origin + '/health')
      await page.evaluate(() => {
        sessionStorage.clear()
        localStorage.removeItem('weknora_token')
        localStorage.removeItem('weknora_refresh_token')
        localStorage.removeItem('weknora_lite_mode')
      })
      for (const path of ['/register?token=unused', '/login', '/join', '/onboarding/workspace', '/platform/organizations']) {
        await page.goto(origin+path)
        await ready()
      }
      assert.deepEqual(errors, [])
      console.log('Reload, cleared browser session, old bookmarks, settings and model controls OK')
    } catch (err) {
      console.error(page.url(), (await page.locator('body').innerText()).slice(0,480), errors)
      throw err
    }
  } finally { await browser.close() }
}
run().catch(err => {console.error(err); process.exitCode=1})
