# Vibe-Fashion 쇼핑몰 구축 프로젝트
이 프로젝트는 바이브코딩 실습용으로 만들어졌습니다.
2026.12.23 첫 커밋을 했습니다
많이 봐주세요 제발~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~`

## 로컬에서 실행하기

- Windows: 프로젝트 폴더에서 터미널을 열고 `python app.py`를 실행합니다.
- macOS/Linux: 터미널에서 `./run.sh`를 실행합니다.
- Python과 `requirements.txt`의 패키지가 설치되어 있어야 합니다. 패키지가 없다면
  `python -m pip install -r requirements.txt`로 설치하세요.
- 서버가 실행되면 브라우저에서 <http://127.0.0.1:5000>을 엽니다.
- 종료하려면 실행 창에서 `Ctrl+C`를 누릅니다.

## 이메일 인증 설정

- `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, 충분히 긴 임의의 `SECRET_KEY`,
  `SITE_URL`을 환경 변수로 설정합니다. `SITE_URL`의 기본값은
  `http://localhost:5000`입니다. 운영 환경에서는 HTTPS 주소를 사용하세요.
- `SESSION_FILE_DIR`을 소스 저장소 외부의 **기존 절대 경로**로 설정합니다.
  미리 디렉터리를 만들고 앱 계정만 읽고 쓸 수 있도록 권한을 제한하세요
  (Linux: `chmod 700`, Windows: 해당 계정만 허용하는 ACL). Azure App
  Service에서는 임시 디렉터리 대신 영구 저장소 경로를 사용합니다. 이 파일
  세션은 인스턴스 간 공유되지 않으므로 여러 인스턴스로 확장하기 전에
  공유 세션 저장소 설계를 확인해야 합니다. 설정이 없으면 인증은 비활성화됩니다.
- Supabase Auth에서 이메일 확인을 활성화하고 URL Configuration의 허용
  Redirect URL에 `<SITE_URL>/auth/confirm`을 추가합니다.
- Auth 이메일 템플릿에서 Confirm signup 링크를
  `{{ .RedirectTo }}?token_hash={{ .TokenHash }}&type=email`로, Reset password
  링크를 `{{ .RedirectTo }}?token_hash={{ .TokenHash }}&type=recovery`로
  설정합니다. 기본 ConfirmationURL 대신 이 링크를 사용해야 서버에서
  인증할 수 있습니다. 인증 링크의 토큰은 일회용이므로 프록시·접근 로그에
  쿼리 문자열이 기록되지 않도록 설정하세요.