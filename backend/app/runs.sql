-- Дополнение схемы 0.5 без перезаписи проектов, JPEG и их внешних ключей.
BEGIN IMMEDIATE;
CREATE UNIQUE INDEX IF NOT EXISTS photo_owner ON photos(id,project_id);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY CHECK(id>0),
    client_id TEXT NOT NULL UNIQUE,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    created_at INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('QUEUED','PROCESSING','ERROR','READY')),
    stage TEXT,
    parameters TEXT NOT NULL,
    frame_count INTEGER NOT NULL CHECK(frame_count BETWEEN 3 AND 80),
    pass_no INTEGER NOT NULL DEFAULT 1 CHECK(pass_no IN (1,2)),
    img_key TEXT UNIQUE,
    geo_key TEXT UNIQUE,
    error TEXT,
    legacy INTEGER NOT NULL DEFAULT 0 CHECK(legacy IN (0,1)),
    UNIQUE(id,project_id),
    UNIQUE(id,status),
    CHECK ((status='ERROR') = (error IS NOT NULL)),
    CHECK (status!='QUEUED' OR stage IS NULL),
    CHECK (status!='PROCESSING' OR stage IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS run_history ON runs(project_id,created_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS run_queue ON runs(status,id);
CREATE TABLE IF NOT EXISTS run_photos (
    id INTEGER PRIMARY KEY CHECK(id>0),
    project_id INTEGER NOT NULL,
    run_id INTEGER NOT NULL,
    photo_id INTEGER NOT NULL,
    position INTEGER NOT NULL CHECK(position>=0),
    used INTEGER CHECK(used IN (0,1)),
    reason TEXT,
    FOREIGN KEY(run_id,project_id) REFERENCES runs(id,project_id),
    FOREIGN KEY(photo_id,project_id) REFERENCES photos(id,project_id),
    UNIQUE(run_id,photo_id),
    UNIQUE(run_id,position),
    CHECK ((used IS 0 AND length(trim(coalesce(reason,'')))>0)
           OR (used IS NOT 0 AND reason IS NULL))
);
CREATE INDEX IF NOT EXISTS run_photo_owner ON run_photos(photo_id,project_id);
CREATE TABLE IF NOT EXISTS models (
    id INTEGER PRIMARY KEY CHECK(id>0),
    run_id INTEGER NOT NULL UNIQUE REFERENCES runs(id),
    file_key TEXT UNIQUE NOT NULL,
    final_status TEXT NOT NULL DEFAULT 'READY' CHECK(final_status='READY'),
    size INTEGER NOT NULL CHECK(size>0),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    checked_points INTEGER,
    matched_points INTEGER,
    FOREIGN KEY(run_id,final_status) REFERENCES runs(id,status) DEFERRABLE INITIALLY DEFERRED,
    CHECK ((checked_points IS NULL AND matched_points IS NULL)
        OR (checked_points IS NOT NULL AND matched_points IS NOT NULL
            AND matched_points BETWEEN 0 AND checked_points))
);

CREATE TRIGGER IF NOT EXISTS run_initial BEFORE INSERT ON runs
WHEN NEW.status!='QUEUED' OR NEW.pass_no!=1 OR NEW.img_key IS NOT NULL OR NEW.geo_key IS NOT NULL
BEGIN SELECT RAISE(ABORT,'Новый запуск должен встать в очередь'); END;
CREATE TRIGGER IF NOT EXISTS run_transition BEFORE UPDATE ON runs
WHEN OLD.status IN ('READY','ERROR')
  OR (OLD.status='QUEUED' AND NEW.status NOT IN ('PROCESSING','ERROR'))
  OR (OLD.status='PROCESSING' AND NEW.status NOT IN ('PROCESSING','READY','ERROR'))
  OR NEW.project_id!=OLD.project_id OR NEW.client_id!=OLD.client_id
  OR NEW.parameters!=OLD.parameters OR NEW.created_at!=OLD.created_at
  OR NEW.frame_count!=OLD.frame_count OR NEW.legacy!=OLD.legacy
  OR (SELECT count(*) FROM run_photos WHERE run_id=OLD.id)!=OLD.frame_count
  OR (NEW.status='READY')!=EXISTS(SELECT 1 FROM models WHERE run_id=OLD.id)
  OR (NEW.status IN ('READY','ERROR') AND EXISTS(
      SELECT 1 FROM run_photos WHERE run_id=OLD.id AND used IS NULL))
BEGIN SELECT RAISE(ABORT,'Недопустимое изменение запуска'); END;
CREATE TRIGGER IF NOT EXISTS snapshot_bounds BEFORE INSERT ON run_photos
WHEN NEW.position >= (SELECT frame_count FROM runs WHERE id=NEW.run_id)
  OR (SELECT status FROM runs WHERE id=NEW.run_id)!='QUEUED'
  OR NEW.used IS NOT NULL
BEGIN SELECT RAISE(ABORT,'Состав уже зафиксирован'); END;
CREATE TRIGGER IF NOT EXISTS snapshot_change BEFORE UPDATE ON run_photos
WHEN NEW.run_id!=OLD.run_id OR NEW.photo_id!=OLD.photo_id
  OR NEW.position!=OLD.position OR NEW.project_id!=OLD.project_id OR OLD.used IS NOT NULL
BEGIN SELECT RAISE(ABORT,'Нельзя заменить снимок запуска'); END;
CREATE TRIGGER IF NOT EXISTS snapshot_delete BEFORE DELETE ON run_photos
WHEN EXISTS(SELECT 1 FROM runs WHERE id=OLD.run_id)
BEGIN SELECT RAISE(ABORT,'Нельзя удалить кадр из состава запуска'); END;
CREATE TRIGGER IF NOT EXISTS model_owner BEFORE INSERT ON models
WHEN NOT EXISTS(SELECT 1 FROM runs WHERE id=NEW.run_id AND status='PROCESSING'
                AND stage='SAVING' AND geo_key IS NOT NULL)
BEGIN SELECT RAISE(ABORT,'Запуск не готов к регистрации модели'); END;
CREATE TRIGGER IF NOT EXISTS immutable_model BEFORE UPDATE ON models
BEGIN SELECT RAISE(ABORT,'Нельзя заменить зарегистрированную модель'); END;
CREATE TRIGGER IF NOT EXISTS registered_model BEFORE DELETE ON models
WHEN EXISTS(SELECT 1 FROM runs WHERE id=OLD.run_id AND status='READY')
BEGIN SELECT RAISE(ABORT,'Нельзя удалить модель готового запуска'); END;
CREATE TRIGGER IF NOT EXISTS immutable_photo BEFORE UPDATE OF project_id,client_id,original,sha256,size ON photos
WHEN EXISTS(SELECT 1 FROM run_photos WHERE photo_id=OLD.id)
BEGIN SELECT RAISE(ABORT,'Оригинал используется в запуске'); END;
PRAGMA user_version=1;
COMMIT;
