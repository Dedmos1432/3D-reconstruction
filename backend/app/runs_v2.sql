-- При переходе на второй проход сохраняем ключ уже опубликованного IMG.
BEGIN IMMEDIATE;
ALTER TABLE runs ADD COLUMN first_img_key TEXT;
CREATE UNIQUE INDEX first_image_packet ON runs(first_img_key) WHERE first_img_key IS NOT NULL;
CREATE TRIGGER run_second_pass BEFORE UPDATE OF pass_no, first_img_key ON runs
WHEN OLD.pass_no!=1 OR NEW.pass_no!=2
  OR OLD.status!='PROCESSING' OR OLD.stage!='MATCHING'
  OR NEW.status!='PROCESSING' OR NEW.stage!='PREPARATION'
  OR OLD.img_key IS NULL OR NEW.first_img_key IS NOT OLD.img_key
  OR NEW.img_key IS NOT NULL OR OLD.geo_key IS NOT NULL OR NEW.geo_key IS NOT NULL
BEGIN SELECT RAISE(ABORT,'Недопустимый повтор обработки серии'); END;
PRAGMA user_version=2;
COMMIT;
