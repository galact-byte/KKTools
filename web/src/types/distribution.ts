export type InstallGame = 'KK' | 'KKS'
export type DistributionGame = InstallGame | 'BOTH'
export type DistributionRoots = Partial<Record<InstallGame, string>>
type StilettoStatus = { status: string; version: string }
export type OverwriteMode = 'keep' | 'ask' | 'silent'
export type DistributionAction = 'copy' | 'overwrite' | 'optional' | 'duplicate' | 'skip'
export type DistributionFilter = DistributionAction | 'all' | 'notRecommended'
export type DistributionChoices = Record<string, boolean>

export interface DistributionFile {
  source: string
  path: string
  kind: string
  game: string
  name: string
  bytes: number
  reason: string
  action: DistributionAction
  destination: string
  installReason: string
  installConflict?: boolean
  notRecommended?: boolean
  installWarning?: string
  choiceId?: string
  choiceLabel?: string
  selected?: boolean
  versionWarnings?: string[]
  removedItems?: Record<string, number[][]>
  upgradeFrom?: string
  encodingWarning?: boolean
  installGame?: InstallGame
  conversionId?: string
  conversionTarget?: InstallGame
  convertedFrom?: string
  conversionError?: string
  author?: string
  guid?: string
  version?: string
  shaders?: string[]
  stiletto?: boolean
  errors?: string[]
  missing?: string[]
  conflicts?: string[]
  modSummary?: {
    total: number
    installing: number
    installed: number
    repository: string[]
    blocked: number
  }
  textureErrors?: string[]
  textureCounts?: Record<string, number>
  textureMatch?: string
  unmatchedCards?: string[]
  unknownCards?: string[]
  matches?: Array<{ card: string; plugin: string; id: string; match: string }>
  referencedBy?: Array<{ card: string; references: number; slot?: number; guid?: string }>
  refs?: Array<{ guid: string; property: string; category: number; slot: number }>
}

export interface DistributionPreview {
  game: DistributionGame
  targetRoot: string
  targetRoots?: DistributionRoots
  conversions?: string[]
  choices?: DistributionChoices
  planHash: string
  overwriteMode: OverwriteMode
  overwriteCount: number
  installCount: number
  installBlocked?: boolean
  installBytes: number
  groups: number
  totalBytes: number
  files: DistributionFile[]
  issues: string[]
  stiletto?: StilettoStatus
  stilettos?: Partial<Record<InstallGame, StilettoStatus>>
}

export interface DistributionInstallResult {
  copied: number
  indexWarning?: string
  overwritten?: number
  backupRoot?: string
  backupRoots?: DistributionRoots
  duplicates: number
  skipped: number
  unselected?: number
  targetRoot?: string
  targetRoots?: DistributionRoots
}
