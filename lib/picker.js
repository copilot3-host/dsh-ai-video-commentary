// Native picker start-directory resolution.
//
// The Windows dialogs (FolderBrowserDialog / OpenFileDialog) remember the last
// location the user visited, which is rarely the folder the caller wants. Every
// picker therefore resolves its start directory here, in a fixed order:
//
//   1. `initial`   — what the field already holds (a folder, or a file we take
//                    the parent of).
//   2. `defaultDir`— the caller's opinion of a sensible place for this field.
//   3. `fallback`  — the module default (原片 for material work).
//
// A candidate that does not exist yet is walked up to its nearest existing
// ancestor so the dialog never opens at "This PC" because of one typo.

import { statSync } from 'node:fs'
import { dirname, normalize, resolve } from 'node:path'

function describe(path) {
  if (!path) return null
  try {
    return { path, isDir: statSync(path).isDirectory() }
  } catch {
    return null
  }
}

function tidy(value) {
  return String(value ?? '')
    .trim()
    .replace(/^"(.*)"$/, '$1')
    .trim()
}

/** The directory a path lives in: the path itself when it is a directory. */
export function dirOf(path) {
  const value = tidy(path)
  if (!value) return ''
  const info = describe(value)
  if (info?.isDir) return normalize(resolve(value))
  return dirname(normalize(resolve(value)))
}

/** Nearest existing directory at or above `path`, or '' when the drive is gone. */
export function nearestExistingDir(path) {
  let current = tidy(path)
  if (!current) return ''
  for (let guard = 0; current && guard < 96; guard += 1) {
    const info = describe(current)
    if (info?.isDir) return normalize(resolve(current))
    const parent = dirname(current)
    if (!parent || parent === current) return ''
    current = parent
  }
  return ''
}

/**
 * Resolve the folder a native picker should open at.
 *
 * @param {object} input
 * @param {string} [input.initial]    current field value (file or folder)
 * @param {string} [input.defaultDir] caller's fallback for this field
 * @param {string} [input.fallback]   module default
 * @param {boolean} [input.asFile]    treat `initial`/`defaultDir` as file paths
 * @returns {string} an existing directory, or '' when nothing resolves
 */
export function resolvePickerStart({ initial, defaultDir, fallback, asFile = false } = {}) {
  const candidates = []
  if (tidy(initial)) candidates.push(asFile ? dirOf(initial) : tidy(initial))
  if (tidy(defaultDir)) candidates.push(asFile ? dirOf(defaultDir) : tidy(defaultDir))
  if (tidy(fallback)) candidates.push(tidy(fallback))
  for (const candidate of candidates) {
    const found = nearestExistingDir(candidate)
    if (found) return found
  }
  return ''
}

/** Escape a value for a single-quoted PowerShell string literal. */
export function psQuote(value) {
  return String(value ?? '').replace(/'/g, "''")
}
