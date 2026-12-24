export type Status = 'pass' | 'warn' | 'fail' | 'skip';
export type Verdict = 'pass' | 'warn' | 'fail';
export type StageState = 'running' | 'done' | 'failed' | 'skipped';
export type Role = 'owner' | 'engineer' | 'viewer';
export type Sensor = 'temp-humidity' | 'pressure' | 'temperature' | 'motion' | 'light';

export interface AnalogInput { name: string; max_volts: number }
export interface LoadOutput { name: string; volts: number; amps: number }

export interface DeviceSpec {
  schema_version: 1;
  name: string;
  summary: string;
  mcu: 'esp32-c3' | 'atmega328p' | null;
  connectivity: 'none' | 'wifi-mqtt';
  power: 'usb-c' | 'lipo-usb-c' | 'dc-12v';
  battery_mah: 500 | 1000 | 2000 | null;
  sensors: Sensor[];
  analog_inputs: AnalogInput[];
  outputs: LoadOutput[];
  status_led: boolean;
  user_button: boolean;
  sample_interval_s: number;
  min_battery_days: number | null;
  ambient_max_c: number;
  enclosure: {
    process: 'fdm' | 'sla' | 'mjf';
    mount: 'desk' | 'wall';
    wall_mm: number;
    corner_radius_mm: number;
    max_size_mm: [number | null, number | null, number | null] | null;
  };
}

export interface Interpretation {
  spec: DeviceSpec;
  assumptions: string[];
  unsupported: { request: string; reason: string }[];
  source: 'claude' | 'offline';
}

export interface Check {
  id: string;
  domain: string;
  title: string;
  status: Status;
  detail: string;
  measured: string;
  limit: string;
  tool: string;
}

export interface Summary {
  parts?: number;
  nets?: number;
  controller?: string;
  pins?: Record<string, string>;
  board_mm?: [number, number];
  case_mm?: [number, number, number];
  case_mass_g?: number;
  board_in_case?: { x: number; y: number; z: number };
}

export interface RevisionRow {
  id: string;
  number: number;
  state: 'queued' | 'running' | 'done' | 'error';
  verdict: Verdict | null;
  stages: Record<string, StageState>;
  counts: Partial<Record<Status, number>>;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  approved_at: string | null;
}

export interface Review {
  summary: string;
  findings: { severity: 'blocker' | 'advice' | 'note'; check_id: string | null; title: string; detail: string }[];
  effort: string;
  effort_reason: string;
}

export interface Revision extends RevisionRow {
  project_id: string;
  spec: DeviceSpec;
  feature_request: string;
  report: { verdict: Verdict; summary: Summary; timings_s: Record<string, number>; checks: Check[] } | null;
  review: Review | null;
  approved_by: string | null;
  approval_note: string | null;
}

export interface ProjectRow { id: string; name: string; brief: string; created_at: string; latest: RevisionRow | null }
/** Examples look like designs, with ids that start with this. */
export const EXAMPLE = 'example-';
export interface ExampleRow { id: string; name: string; brief: string; board_mm: [number, number]; latest: RevisionRow }
export interface Project { id: string; name: string; brief: string; revisions: RevisionRow[] }
export type AccountStatus = 'guest' | 'pending' | 'approved' | 'declined' | 'active';
export interface Me { name: string; email: string; role: Role; organization: string; status: AccountStatus; ai: boolean }
export interface Site {
  operator: string; guests: boolean; sign_up: boolean; approval: boolean;
  guest_daily_ai_usd: number; guest_daily_builds: number; daily_ai_usd: number;
}
export interface SessionInfo { me: Me | null; site: Site }
export interface SignupRequest { name: string; email: string; organization: string; asked_at: string; decision: 'approved' | 'declined' | null }
export interface Usage {
  builds: number; builds_limit: number | null; builds_period: 'day' | 'month'; builds_reset_at: string;
  ai_cost_usd: number; ai_limit_usd: number | null; ai_period: 'day' | 'month'; ai_reset_at: string;
  ai: { kind: string; effort: string; calls: number; input_tokens: number; output_tokens: number; cost_usd: number }[];
}
export interface Team {
  members: { id: string; name: string; email: string; role: Role }[];
  invitations: { id: string; email: string; role: Role; expires_at: string }[];
}
export interface AuditEntry { at: string; who: string; action: string; target: string; detail: Record<string, unknown> }
export interface PackageFile { path: string; size: number }

export const SENSORS: { id: Sensor; label: string; part: string }[] = [
  { id: 'temp-humidity', label: 'Air temperature and humidity', part: 'SHT40' },
  { id: 'pressure', label: 'Air pressure', part: 'BME280' },
  { id: 'temperature', label: 'Board temperature', part: 'TMP102' },
  { id: 'motion', label: 'Motion and tilt', part: 'LIS3DH' },
  { id: 'light', label: 'Ambient light', part: 'TSL2591' },
];
export const STAGES: { id: string; label: string }[] = [
  { id: 'circuit', label: 'Circuit' },
  { id: 'board', label: 'Board' },
  { id: 'enclosure', label: 'Enclosure' },
  { id: 'firmware', label: 'Firmware' },
  { id: 'package', label: 'Package' },
];
export const VERDICTS: Record<Verdict, string> = { pass: 'Checks passed', warn: 'Passed with warnings', fail: 'Do not build' };

export function emptySpec(): DeviceSpec {
  return {
    schema_version: 1, name: '', summary: '', mcu: null, connectivity: 'wifi-mqtt', power: 'usb-c', battery_mah: null,
    sensors: ['temp-humidity'], analog_inputs: [], outputs: [], status_led: true, user_button: false, sample_interval_s: 60,
    min_battery_days: null, ambient_max_c: 40,
    enclosure: { process: 'fdm', mount: 'desk', wall_mm: 2.4, corner_radius_mm: 6, max_size_mm: null },
  };
}
