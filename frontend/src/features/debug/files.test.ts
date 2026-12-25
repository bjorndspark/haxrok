// @vitest-environment node
/// <reference types="node" />
import { execFileSync } from "node:child_process"
import { chmodSync, mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"
import { afterEach, beforeEach, describe, expect, it } from "vitest"

import { runFiles, sentFiles } from "./files"

/** `scripts/agent/` is beside `frontend/`; docker-compose.yml mounts it there. */
const REVIEW_SH = path.resolve(import.meta.dirname, "../../../../scripts/agent/review.sh")

/** In every layout, and never sent: backups, and files of other kinds. */
const NEVER_SENT = [
  "board-backups/board.kicad_sch",
  "board-backups/board.kicad_pcb",
  ".history/board.kicad_sch",
  "sheets/old-backups/power.kicad_sch",
  "board.kicad_prl",
  "models/usb.step",
  "notes.txt",
]

let root: string
let project: string
let bin: string

beforeEach(() => {
  root = mkdtempSync(path.join(tmpdir(), "files-test-"))
  project = path.join(root, "project")
  bin = path.join(root, "bin")
  mkdirSync(project)
  mkdirSync(bin)
  // review.sh pipes a tar of its files to `docker compose exec`: this one
  // prints the tar's file names instead.
  writeFileSync(path.join(bin, "docker"), "#!/bin/sh\nexec tar -tf -\n")
  chmodSync(path.join(bin, "docker"), 0o755)
})

afterEach(() => {
  rmSync(root, { recursive: true })
})

function layOut(files: string[]): void {
  for (const file of files) {
    const target = path.join(project, file)
    mkdirSync(path.dirname(target), { recursive: true })
    writeFileSync(target, "")
  }
}

/** The files the web page sends in review mode. */
function webPicks(sendBoard: boolean): string[] {
  const files = readdirSync(project, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => ({
      path: path.relative(project, path.join(entry.parentPath, entry.name)),
      file: new Blob([]),
    }))
  return runFiles(sentFiles(files), { review: true, sendBoard })
    .map((f) => f.path)
    .sort()
}

/** The files `review.sh prepare` sends. */
function scriptPicks(sendBoard: boolean): string[] {
  const args = [REVIEW_SH, "prepare", project, ...(sendBoard ? ["--pcb"] : [])]
  const names = execFileSync("bash", args, {
    encoding: "utf8",
    env: { ...process.env, PATH: `${bin}:${process.env.PATH ?? ""}` },
  })
  return names
    .trim()
    .split("\n")
    .map((name) => name.replace(/^\.\//, ""))
    .sort()
}

describe("the files that leave the project folder", () => {
  it.each([
    {
      layout: "a project with a .kicad_pro",
      sent: [
        "board.kicad_pro",
        "board.kicad_sch",
        "board.review.json",
        "sheets/usb c.kicad_sch",
        "sheets/POWER.KICAD_SCH",
      ],
      boards: ["board.kicad_pcb"],
      unsent: ["other.kicad_pcb", "other.review.json", "sheets/usb c.kicad_pcb"],
    },
    {
      layout: "sheets with no .kicad_pro",
      sent: ["board.kicad_sch", "sheets/power.kicad_sch"],
      boards: ["board.kicad_pcb", "sheets/power.kicad_pcb"],
      unsent: ["other.kicad_pcb", "board.review.json"],
    },
  ])("are the same for the web page and review.sh: $layout", ({ sent, boards, unsent }) => {
    layOut([...sent, ...boards, ...unsent, ...NEVER_SENT])
    for (const sendBoard of [false, true]) {
      const expected = [...sent, ...(sendBoard ? boards : [])].sort()
      expect(webPicks(sendBoard)).toEqual(expected)
      expect(scriptPicks(sendBoard)).toEqual(expected)
    }
  })
})
