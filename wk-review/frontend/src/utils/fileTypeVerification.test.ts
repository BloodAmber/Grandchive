import assert from 'node:assert/strict'
import test from 'node:test'

import { shouldRejectKnowledgeFileType } from './fileTypeVerification.ts'

test('shouldRejectKnowledgeFileType accepts HTML in the fallback whitelist', () => {
  assert.equal(shouldRejectKnowledgeFileType('page.html'), false)
  assert.equal(shouldRejectKnowledgeFileType('legacy.HTM'), false)
  assert.equal(shouldRejectKnowledgeFileType('payload.exe'), true)
})

test('shouldRejectKnowledgeFileType preserves dynamic whitelist behavior', () => {
  assert.equal(shouldRejectKnowledgeFileType('custom.xyz', ['xyz']), false)
  assert.equal(shouldRejectKnowledgeFileType('page.html', ['pdf']), true)
  assert.equal(shouldRejectKnowledgeFileType('page.html', []), false)
})

test('XMind uploads work before engine discovery and respect discovered capabilities', () => {
  for (const filename of ['architecture.xmind', 'ARCHITECTURE.XMIND']) {
    assert.equal(shouldRejectKnowledgeFileType(filename), false)
    assert.equal(shouldRejectKnowledgeFileType(filename, []), false)
    assert.equal(shouldRejectKnowledgeFileType(filename, new Set()), false)
    assert.equal(shouldRejectKnowledgeFileType(filename, ['pdf', 'xmind']), false)
    assert.equal(shouldRejectKnowledgeFileType(filename, ['pdf']), true)
  }
})

test('Kingsoft WPS Office trio (.wps, .et, .dps) is accepted in default and dynamic whitelists', () => {
  for (const filename of ['制度汇编.wps', 'CONTRACT.WPS', '预算表.et', '路演.dps']) {
    assert.equal(shouldRejectKnowledgeFileType(filename), false)
    assert.equal(shouldRejectKnowledgeFileType(filename, []), false)
    assert.equal(shouldRejectKnowledgeFileType(filename, ['wps', 'et', 'dps']), false)
  }
})

const EXTENDED_OFFICE_TYPES = [
  'docm',
  'xlsm',
  'pptm',
  'odt',
  'ods',
  'odp',
  'rtf',
  'xlsb',
  'xltx',
] as const

test('extended Office formats are accepted by default and dynamic whitelists regardless of filename case', () => {
  const dynamicSet = new Set<string>(EXTENDED_OFFICE_TYPES)

  for (const ext of EXTENDED_OFFICE_TYPES) {
    const mixedCase = ext[0].toUpperCase() + ext.slice(1)
    for (const filename of [`sample.${ext}`, `SAMPLE.${ext.toUpperCase()}`, `Report.${mixedCase}`]) {
      assert.equal(shouldRejectKnowledgeFileType(filename), false, `default should accept ${filename}`)
      assert.equal(shouldRejectKnowledgeFileType(filename, []), false, `empty array should fall back for ${filename}`)
      assert.equal(shouldRejectKnowledgeFileType(filename, new Set()), false, `empty set should fall back for ${filename}`)
      assert.equal(shouldRejectKnowledgeFileType(filename, [ext]), false, `dynamic array should accept ${filename}`)
      assert.equal(shouldRejectKnowledgeFileType(filename, dynamicSet), false, `dynamic set should accept ${filename}`)
      assert.equal(shouldRejectKnowledgeFileType(filename, ['pdf']), true, `dynamic whitelist without ${ext} should reject ${filename}`)
    }
  }
})

test('unknown extensions are rejected under both default and extended dynamic whitelists', () => {
  for (const filename of ['macro.docz', 'SHEET.ODSX', 'archive.unknown', 'README']) {
    assert.equal(shouldRejectKnowledgeFileType(filename), true, `default should reject ${filename}`)
    assert.equal(
      shouldRejectKnowledgeFileType(filename, [...EXTENDED_OFFICE_TYPES]),
      true,
      `dynamic whitelist should reject ${filename}`,
    )
  }
})
