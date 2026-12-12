-- Application-owned storage; original Moodle tables remain unchanged.
CREATE TABLE IF NOT EXISTS app_mentor_assignments (
    student_id BIGINT NOT NULL PRIMARY KEY,
    mentor_name VARCHAR(255) NOT NULL,
    mentor_email VARCHAR(255) NOT NULL DEFAULT '',
    mentor_phone VARCHAR(100) NOT NULL DEFAULT '',
    assigned_by BIGINT NOT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT app_mentor_student_fk FOREIGN KEY (student_id) REFERENCES mdl_user(id),
    CONSTRAINT app_mentor_actor_fk FOREIGN KEY (assigned_by) REFERENCES mdl_user(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
