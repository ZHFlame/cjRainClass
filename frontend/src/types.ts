export interface Me {
  id: number;
  name: string;
  student_number: string;
  role: "admin" | "user";
  csrf_token: string;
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

export interface Account {
  id: number;
  ykt_uid: string;
  name: string;
  school_number: string | null;
  school: string | null;
  status: "active" | "expired" | string;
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
