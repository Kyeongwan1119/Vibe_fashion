CREATE UNIQUE INDEX IF NOT EXISTS refunds_one_requested_per_order
    ON public.refunds (order_id)
    WHERE status = 'requested';

ALTER TABLE public.refunds ENABLE ROW LEVEL SECURITY;

GRANT SELECT, INSERT ON public.refunds TO authenticated;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename = 'refunds'
          AND policyname = 'refunds_select_own'
    ) THEN
        CREATE POLICY refunds_select_own
            ON public.refunds
            FOR SELECT
            TO authenticated
            USING (profile_id = (SELECT auth.uid()));
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename = 'refunds'
          AND policyname = 'refunds_insert_own_requested'
    ) THEN
        CREATE POLICY refunds_insert_own_requested
            ON public.refunds
            FOR INSERT
            TO authenticated
            WITH CHECK (
                profile_id = (SELECT auth.uid())
                AND status = 'requested'
                AND amount = 0
                AND category IN (
                    '단순변심',
                    '상품불량',
                    '배송오류',
                    '사이즈불일치',
                    '기타'
                )
                AND length(btrim(reason)) > 0
            );
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION public.process_order_refund(
    p_profile_id uuid,
    p_order_id uuid,
    p_category text,
    p_reason text
)
RETURNS TABLE (refund_id uuid, amount numeric)
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
    v_order_profile_id uuid;
    v_order_status text;
    v_shipping_fee numeric;
    v_refund_id uuid;
    v_refund_profile_id uuid;
    v_refund_category text;
    v_refund_reason text;
    v_refund_amount numeric;
    v_item_count bigint;
    v_product_total numeric;
    v_refund_total numeric;
BEGIN
    IF p_category IS NULL OR p_category NOT IN (
        '단순변심',
        '상품불량',
        '배송오류',
        '사이즈불일치',
        '기타'
    ) OR p_reason IS NULL OR length(btrim(p_reason)) = 0 THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'invalid_refund_request';
    END IF;

    SELECT o.profile_id, o.status, o.shipping_fee
    INTO v_order_profile_id, v_order_status, v_shipping_fee
    FROM public.orders AS o
    WHERE o.id = p_order_id
    FOR UPDATE;

    IF NOT FOUND OR v_order_profile_id IS DISTINCT FROM p_profile_id THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0002',
            MESSAGE = 'order_not_owned';
    END IF;

    SELECT r.id, r.profile_id, r.category, r.reason, r.amount
    INTO v_refund_id, v_refund_profile_id, v_refund_category,
         v_refund_reason, v_refund_amount
    FROM public.refunds AS r
    WHERE r.order_id = p_order_id
      AND r.status = 'requested'
    FOR UPDATE;

    IF NOT FOUND
       OR v_refund_profile_id IS DISTINCT FROM p_profile_id
       OR v_refund_category IS DISTINCT FROM p_category
       OR v_refund_reason IS DISTINCT FROM p_reason THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'requested_refund_not_found';
    END IF;

    IF v_order_status NOT IN ('delivered', 'refund_requested') THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_not_delivered';
    END IF;

    IF v_order_status = 'refund_requested' AND v_refund_amount <> 0 THEN
        RETURN QUERY SELECT v_refund_id, v_refund_amount;
        RETURN;
    END IF;

    SELECT COUNT(*), COALESCE(SUM(oi.price * oi.quantity), 0)
    INTO v_item_count, v_product_total
    FROM public.order_items AS oi
    WHERE oi.order_id = p_order_id;

    IF v_item_count = 0 THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'order_items_not_found';
    END IF;

    v_refund_total := v_product_total;
    IF p_category IN ('상품불량', '배송오류') THEN
        v_refund_total := v_refund_total + COALESCE(v_shipping_fee, 0);
    END IF;

    UPDATE public.refunds AS r
    SET amount = v_refund_total
    WHERE r.id = v_refund_id
      AND r.status = 'requested';

    IF NOT FOUND THEN
        RAISE EXCEPTION USING
            ERRCODE = 'P0001',
            MESSAGE = 'refund_update_failed';
    END IF;

    IF v_order_status = 'delivered' THEN
        UPDATE public.orders AS o
        SET status = 'refund_requested'
        WHERE o.id = p_order_id
          AND o.profile_id = p_profile_id
          AND o.status = 'delivered';

        IF NOT FOUND THEN
            RAISE EXCEPTION USING
                ERRCODE = 'P0001',
                MESSAGE = 'order_status_update_failed';
        END IF;
    END IF;

    RETURN QUERY SELECT v_refund_id, v_refund_total;
END;
$$;

REVOKE ALL ON FUNCTION public.process_order_refund(uuid, uuid, text, text)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.process_order_refund(uuid, uuid, text, text)
    TO service_role;
