export interface Me {
  id: number;
  name: string;
  student_number: string;
  role: "admin" | "user";
  csrf_token: string;
}

export interface PlanRun {
  id: number;
  plan: string;
  run_date: string;
  status: string;
  checked: number;
  skipped: number;
  failed: number;
  message: string;
  started_at: string;
  finished_at: string | null;
}

export interface PlanInfo {
  key: "morning" | "afternoon";
  label: string;
  time: string;
  description: string;
  enabled: boolean;
  joined_at: string | null;
  last_run: PlanRun | null;
}

export interface PlansResponse {
  timezone: string;
  plans: PlanInfo[];
}

export interface AdminUser {
  id: number;
  name: string;
  student_number: string;
  role: "admin" | "user";
  is_active: boolean;
  last_login_at: string | null;
  created_at: string;
}

export interface SetupStatus {
  initialized: boolean;
}

export interface AdminLog {
  id: string;
  kind: "audit" | "checkin" | "answer";
  action: string;
  label: string;
  status: "success" | "warning" | "danger" | "info" | string;
  user_id: number | null;
  user_name: string;
  student_number: string;
  account_id: number | null;
  account_name: string | null;
  message: string;
  detail: string;
  created_at: string;
}

export interface Account {
  id: number;
  ykt_uid: string;
  name: string;
  school_number: string | null;
  school: string | null;
  has_avatar: boolean;
  status: "active" | "expired" | "unauthorized" | string;
  authorized: boolean;
  authorization_message: string;
  last_verified_at: string | null;
  last_inspected_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Classroom {
  classroomId: string | number | null;
  classroomName?: string | null;
  courseId?: string | number | null;
  courseName?: string | null;
  lessonId: string | number | null;
  role?: number | null;
  openTeacher?: boolean | null;
  teacherAvatar?: string | null;
  clone?: boolean | null;
}

export interface LessonsResponse {
  account_id: number;
  classrooms: Classroom[];
}

export interface QrSession {
  login_id: string;
  image_url: string;
  expires_at: string;
}

export interface QrStatus {
  status: "pending" | "success" | "expired" | "failed";
  account_id: number | null;
  error: string | null;
  expires_at: string;
}

export interface Checkin {
  id: number;
  account_id: number;
  classroom_id: string;
  lesson_id: string;
  course_name: string;
  classroom_name: string;
  request_ok: boolean;
  attend_status: boolean | null;
  error_code: number | null;
  error_message: string;
  message: string;
  already: boolean;
  readback_attempts: number;
  next_readback_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AppSettings {
  checkin_source: number;
  dynamic_checkin_source: number;
  upstream_base_url: string;
  version: string;
  qr_ttl_seconds: number;
}

export interface ApiDetail {
  code?: string;
  message?: string;
  ykt_code?: number | null;
  hint?: string;
}


export interface AppNotification {
  id: number;
  type: string;
  title: string;
  body: string;
  url: string;
  related_account_id: number | null;
  read_at: string | null;
  created_at: string;
}

export interface NotificationsResponse {
  items: AppNotification[];
  unread_count: number;
}

export interface PushPublicKey {
  public_key: string;
}


export interface ClassroomSlide {
  index: number;
  image_url: string;
  thumbnail_url: string;
  has_problem: boolean;
}

export interface ClassroomOption {
  key: string;
  value: string;
  image?: string | null;
  /** 选项在课件中的视觉位置，用于还原两列 PPT 的阅读顺序。 */
  left?: number | null;
  top?: number | null;
  width?: number | null;
  height?: number | null;
}

export interface ClassroomBlank {
  num: number;
  score: number;
  caseSensitive?: boolean;
  fuzzyMatch?: boolean;
}

export interface ClassroomAttempt {
  late: boolean;
  success: boolean;
  at: string;
  attempt: number;
  answer: string | string[] | null;
  message?: string;
}

export interface ClassroomProblem {
  problemId: string;
  problemType: number;
  body: string;
  score: number;
  options: ClassroomOption[];
  blanks: ClassroomBlank[];
  images?: string[];
  pollingCount?: number | null;
  limit: number;
  dt: number | null;
  deadline_ms: number | null;
  remaining_ms: number | null;
  late: boolean;
  extended_seconds: number;
  slide_index?: number | null;
  presentation_id?: string | null;
  published?: boolean;
  submitted?: ClassroomAttempt | null;
  last_attempt?: ClassroomAttempt | null;
}

export interface ClassroomEvent {
  type: string;
  code: string | null;
  title: string;
  dt: number | null;
  si: number | null;
  limit: number | null;
  problemId: string | null;
  presentationId: string | null;
}

export interface ClassroomPresentation {
  id: string;
  title: string;
  active: boolean;
  loaded: boolean;
  width: number;
  height: number;
  slide_count: number;
  revision: number;
  slides: ClassroomSlide[];
}

export interface ClassroomSnapshot {
  instance_id: string;
  version: number;
  status: string;
  connection: string;
  error: string;
  lesson_finished: boolean;
  account_id: number;
  lesson_id: string;
  classroom_id: string;
  course_name: string;
  classroom_name: string;
  source: number;
  trace_enabled: boolean;
  presentation_id: string;
  presentation_title: string;
  presentation_count: number;
  presentations: ClassroomPresentation[];
  width: number;
  height: number;
  slide_index: number;
  total_slides: number;
  slides: ClassroomSlide[];
  active_problem: ClassroomProblem | null;
  unlocked_problems: ClassroomProblem[];
  preview_problems: ClassroomProblem[];
  latest_problem_id: string | null;
  timeline: ClassroomEvent[];
  submitted: Record<string, ClassroomAttempt>;
  last_attempts: Record<string, ClassroomAttempt>;
  checkin?: {
    request_ok: boolean;
    attend_status: boolean | null;
    source: number;
    error_message: string;
    updated_at: string;
  } | null;
  server_time_ms: number;
  updated_at: string;
}
