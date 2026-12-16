export type InstallGame = 'KK' | 'KKS'
export type DistributionGame = InstallGame | 'BOTH'
export type DistributionRoots = Partial<Record<InstallGame, string>>
type StilettoStatus = { status: string; version: string }
export type OverwriteMode = 'keep' | 'ask' | 'silent'
export type DistributionAction = 'copy' | 'overwrite' | 'duplicate' | 'skip'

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
    unmatchedItems: string[]
  }
  textureErrors?: string[]
  textureCounts?: Record<string, number>
  textureMatch?: string
  unmatchedCards?: string[]
  unknownCards?: string[]
  matches?: Array<{ card: string; plugin: string; id: string; match: string }>
  referencedBy?: Array<{ card: string; references: number; slot?: number; guid?: string }>
  refs?: Array<{ guid: string; property: string; category: number; slot: number; propertyState?: 'verified' | 'unknown' | 'conflict' }>
}

export interface DistributionPreview {
  game: DistributionGame
  targetRoot: string
  targetRoots?: DistributionRoots
  conversions?: string[]
  planHash: string
  overwriteMode: OverwriteMode
  overwriteCount: number
  installCount: number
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
  overwritten?: number
  backupRoot?: string
  backupRoots?: DistributionRoots
  duplicates: number
  skipped: number
  targetRoot?: string
  targetRoots?: DistributionRoots
}
