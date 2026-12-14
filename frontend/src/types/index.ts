export type UserRole = "ADMIN" | "TRAINER" | "LEARNER";

export interface UserSummary {
  id: number;
  email: string;
  username: string;
  role: UserRole;
  is_active: boolean;
  must_change_password: boolean;
  full_name?: string | null;
  code?: string | null;
  batch_id?: number | null;
  batch_name?: string | null;
  course_name?: string | null;
  joining_date?: string | null;
}

export interface NotificationItem {
  id: number;
  title: string;
  message: string;
  event_type: string;
  reference_type?: string | null;
  reference_id?: number | null;
  target_route?: string | null;
  is_read: boolean;
  created_at: string;
}
