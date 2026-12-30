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
- 로그인할 때는 `127.0.0.1`과 `localhost` 중 한 주소를 계속 사용하세요.
  두 주소의 브라우저 세션은 서로 공유되지 않습니다.
- 종료하려면 실행 창에서 `Ctrl+C`를 누릅니다.

## 상품 표시

- 메인 화면에는 Supabase `products`의 활성 추천 상품 최대 4개를 표시합니다.
  상품명, 가격, 이미지와 색상은 해당 상품 및 `product_options` 데이터에서
  가져옵니다. 이미지가 없으면 상품 이미지가 없다는 안내를 표시합니다.
- 상품 정보는 화면에서 수정되지 않습니다. 변경하려면 Supabase의 상품과
  옵션 데이터를 수정해야 합니다. 공개 RLS 정책은 두 테이블의 활성 상품과
  해당 옵션 조회를 허용해야 합니다.

## 이메일 인증 설정

- `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, 충분히 긴 임의의 `SECRET_KEY`
  또는 `FLASK_SECRET_KEY`, `SITE_URL`을 환경 변수로 설정합니다. Azure App
  Service에서는 이 값을 Configuration의 Application settings에도 등록하세요.
  두 비밀키
  이름이 모두 설정되어 있으면 `SECRET_KEY`가 우선합니다. `SITE_URL`을 설정하지
  않으면 현재 요청 origin을 사용합니다. 운영 환경에서는 HTTPS 주소를 설정하세요.
- Flask-Session 파일 세션은 기본 `flask_session` 위치를 사용합니다.
  Azure App Service에서는 시작 시 해당 위치의 읽기·쓰기를 확인하지만,
  재배포·재시작 이후의 지속성은 보장하지 않습니다. 배포 환경에서 해당 위치가
  안전하고 쓰기 가능하며 지속되는지 별도로 확인하세요. 파일 세션은 인스턴스 간
  공유되지 않으므로 여러 인스턴스로 확장하기 전에 공유 저장소를 구성해야 합니다.
  필수 Supabase 키 또는 secret key가 없으면 인증이 비활성화되고 로그에 누락된
  설정 이름이 표시됩니다.
- 세션 쿠키에는 세션 식별자만 저장하며 `HttpOnly`, `SameSite=Lax`를 적용합니다.
  Azure App Service 또는 `SITE_URL`이 HTTPS인 환경에서는 `Secure`도 적용합니다.
  다른 HTTPS 배포에서도 반드시 HTTPS `SITE_URL`을 설정하세요.
- `SITE_URL`은 사용자가 실제로 접속하는 주소와 같은 hostname을 사용합니다.
  예를 들어 `127.0.0.1`로 접속하면 `SITE_URL`도 `127.0.0.1`로 설정하고,
  `localhost`로 접속하면 `localhost`로 설정합니다. Supabase Auth의 URL
  Configuration 허용 Redirect URL에 `<SITE_URL>/auth/confirm`,
  `<SITE_URL>/auth/reset-password`, `<SITE_URL>/auth/callback`을 모두 추가합니다.
- Microsoft 소셜 로그인을 사용하려면 Supabase Auth의 Azure provider를 활성화하고
  Client ID와 Client Secret을 설정하세요. Supabase 대시보드가 안내하는 Azure
  애플리케이션의 redirect URI도 등록해야 합니다. 로그인 화면의 Microsoft 버튼은
  Azure provider로 이동하며, MS와 Kakao OAuth는 `/auth/callback`을 공용으로
  사용합니다.
- 카카오 소셜 로그인을 사용하려면 Supabase Auth에서 Kakao provider를 활성화하고
  카카오 앱의 인증 정보를 설정하세요. Supabase가 안내하는 redirect URI를 카카오
  앱에 등록하고, 공용 콜백에서 사용할 이메일 제공에 동의할 수 있도록 설정하세요.
  카카오 로그인은 기존 카카오 세션이 있어도 `prompt=login`으로 재인증을 요청합니다.
  카카오톡 인앱 브라우저에서는 카카오의 제한으로 이 옵션을 사용할 수 없으므로
  일반 브라우저에서 이용하세요. 기존 동의 항목은 매번 다시 표시되지 않을 수 있습니다.
- 가입 확인 및 비밀번호 재설정 메일 템플릿은 기본 `{{ .ConfirmationURL }}`을
  그대로 사용합니다. PKCE 인증 코드는 해당 이메일 요청을 시작한 같은 브라우저의
  서버 세션에 보관된 verifier와 교환합니다. verifier가 없는 다른 브라우저에서는
  인증되지 않습니다. 인증 토큰은 Flask session 딕셔너리에 넣지 않고, 서버 측
  세션 저장소에 연결된 별도 캐시 키로 보관합니다.
- 이메일 발송 제한으로 회원가입이 실패하면 제한이 해제된 후 다시 시도하세요.
  Supabase 기본 이메일 서비스는 발송량이 제한되므로 운영 시에는 커스텀 SMTP를
  설정하고 [이메일 발송 제한](https://supabase.com/docs/guides/auth/rate-limits)을
  확인하세요.
- 이메일 링크로 확인을 마치면 가입자는 로그인 화면으로 이동하고 직접 로그인합니다.
  인증 페이지에서 URL fragment가 전달되는 기존 링크는 브라우저가 fragment를
  서버에 POST한 뒤 주소에서 제거합니다.
- 로그아웃하면 현재 브라우저의 서버 세션을 삭제하고 Supabase의 현재 세션을
  종료합니다. 로그아웃 요청은 CSRF 보호를 위해 POST로 처리합니다. Supabase 연결
  실패 시 로컬 로그아웃과 함께 오류를 표시합니다.
- 로그인된 요청은 매번 별도 Supabase 클라이언트를 만들고 서버에 저장된 사용자
  access token을 PostgREST에 전달합니다. 만료된 토큰은 서버 측 refresh token으로
  갱신하며, 갱신 실패 시 세션을 삭제하고 재로그인을 안내합니다. `profiles`,
  `carts`, `orders`, `refunds`를 구현할 때는 요청 범위의 `g.supabase`를 사용하고
  각 테이블의 RLS 정책을 Supabase에서 설정해야 합니다. 마이페이지는 `profiles`의
  본인 정보를 조회하며, 이름과 전화번호 수정은 아직 저장되지 않습니다. 주문 내역은
  본인 주문과 주문 상품을 조회해 표시합니다. 환불 내역은 본인 환불 신청과 관련
  주문번호를 조회해 표시합니다.
  배송 완료 주문의 환불 신청은 사용자 JWT로 `profile_id`, `order_id`, `category`,
  `reason`만 `refunds`에 저장합니다. 서버 전용 `SUPABASE_SECRET_KEY`로 호출하는
  `process_order_refund` RPC가 신청자·주문 소유권·상태를 재검증하고 환불 금액 계산과
  주문 상태 변경을 한 트랜잭션으로 처리합니다. `supabase/migrations`의 마이그레이션을
  Supabase 프로젝트에 적용해야 하며, 이 키는 서버에만 보관해야 합니다. 같은 사유의
  `requested` 신청을 다시 제출하면 기존 신청 처리를 재시도하며, 다른 내용의 중복
  신청은 차단됩니다.
  주문서 제출 시에는 본인 장바구니와 현재 상품·옵션을
  확인해 `pending` 주문 및 가격 스냅샷을 저장합니다. 사용자 JWT로 처음 생성된 주문의
  금액은 기본값 `0`이며, 서버가 현재 가격·수량을 다시 검증한 뒤 주문 금액 설정 RPC로
  배송비와 최종 금액을 저장하고 `/payment/checkout/<order_id>`로 이동합니다.
  실제 토스페이먼츠 결제를 사용하려면 `TOSSPAYMENTS_CLIENT_KEY`와
  `TOSSPAYMENTS_SECRET_KEY` 환경 변수에 같은 상점·환경의 API 개별 연동 키
  (`test_ck_`/`test_sk_` 또는 `live_ck_`/`live_sk_`)를 설정하세요. 클라이언트 키만
  브라우저 결제창에 전달되며 시크릿 키는 서버 승인 요청에만 사용됩니다.
  Azure App Service에서는 두 키를 Application settings에 등록하고 앱을 다시 시작하세요.
  `supabase/migrations/20261230103000_toss_payments.sql`과
  `supabase/migrations/20261230104000_set_pending_order_amount.sql`을 적용해 결제 키
  컬럼과 사용자 JWT로 금액을 검증·저장하는 RPC를 설정하세요. 결제 승인 중 주문 확정이
  실패하면 서버가 결제 자동 취소를 시도합니다.
  `CARD` 결제창을 기준으로 구현되어 있으며 결제창 페이지는 본인 소유의 `pending`
  주문과 계산된 금액을 확인합니다. 결제 최종 승인 후에 현재 상품 가격·재고를 다시
  확인하고 재고 차감 및 장바구니 삭제를 수행합니다. 기존 환불 신청 흐름은 토스페이먼츠 취소 API와 별도로
  운영됩니다. 기본적으로 더미 결제는 비활성화되어 있습니다. 로컬 또는 Azure의 테스트
  배포에서 `DUMMY_PAYMENT_ENABLED=true`를 환경 변수로 명시하면 주문 접수 화면에
  별도의 테스트 결제 확인 버튼을 표시합니다. 주문하기만으로는 결제나 재고 변경이
  진행되지 않습니다. Azure에서는 Application settings에 추가한 후 앱을 다시
  시작하세요. `true` 이외의 값이나 미설정 시 비활성화됩니다.
  **활성화된 앱의 모든 로그인 사용자가 실제 결제 없이 주문을 `paid`로 만들 수
  있으며 실제 재고와 장바구니가 변경됩니다.** 테스트 전용 Supabase 프로젝트를
  권장하며, 운영 데이터를 사용하는 경우 이 위험에 유의하세요. 기존 `pending`
  주문은 설정을 켜도 자동으로 변경되지 않습니다. 테스트 종료 후 설정을 제거하고
  앱을 다시 시작하세요. 더미 결제 주문은 DB에서 실제 결제 주문과 구분되지 않습니다.
  확정 요청은 사용자 JWT로 본인 소유의 `pending` 주문과 저장된 주문 금액이 현재
  상품 가격·재고 검증 결과와 일치하는지 확인한 뒤, 서버 환경 변수
  `SUPABASE_SECRET_KEY`로 조건부 재고 차감, 장바구니 항목 삭제,
  `paid`/`paid_at` 저장을 순서대로 수행합니다. 이 흐름은
  RPC나 단일 DB 트랜잭션을 사용하지 않으므로 중간 단계가 실패하면 앞선 변경이
  자동 롤백되지 않습니다. 실패 화면의 안내에 따라 중복 요청하지 말고 수동으로
  상태를 확인하세요. 서버 전용 키를 브라우저 코드나 로그에 노출하지 마세요. 그 밖의
  RLS 정책은 프로젝트에 포함되어 있지 않으므로 Supabase에서 본인 프로필·장바구니
  조회, 본인 주문 조회·생성, 해당 주문 상세(order_items) 조회·생성 권한을 설정해야
  합니다. 환불 테이블의 본인 조회·신청 정책과 처리 RPC 권한은 마이그레이션에서
  설정합니다.
- `/order/complete/<order_id>`는 로그인한 사용자 본인의 주문만 보여주며, 주문번호,
  배송지, 상품 목록, 결제 금액과 상태를 표시합니다. 타인의 주문 ID는 조회할 수 없습니다.
- 이메일 인증 계정은 마이페이지에서 현재 비밀번호를 확인한 후 비밀번호를 변경할
  수 있습니다. 새 비밀번호에는 회원가입과 동일하게 Supabase Auth의 비밀번호
  정책이 적용됩니다. 소셜 계정만 연결된 사용자는 변경 메뉴를 볼 수 없습니다.
  비밀번호 변경에는 관리자 키 대신 로그인 사용자의 access token을 사용합니다.
- 프록시, 웹 서버 및 외부 로깅에서도 인증 헤더와 토큰이 기록되지 않도록 설정하세요.
