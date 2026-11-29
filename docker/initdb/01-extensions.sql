-- 컨테이너를 처음 만들 때 한 번만 실행됩니다.
-- (docker compose down -v 로 데이터를 지우면 다음 up 에서 다시 실행됩니다.)
--
-- 확장을 여기서 켜 두면 세 사람 모두 같은 상태에서 시작합니다.
-- Alembic 마이그레이션에 CREATE EXTENSION 을 넣지 않는 이유:
-- 확장 설치는 보통 수퍼유저 권한이 필요해서, 권한이 제한된 배포 환경에서
-- 마이그레이션 전체가 실패할 수 있습니다. 환경 준비와 스키마 변경은 분리합니다.
CREATE EXTENSION IF NOT EXISTS vector;