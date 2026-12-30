const tossPaymentButton = document.getElementById("toss-payment-button");

if (tossPaymentButton) {
  tossPaymentButton.addEventListener("click", async () => {
    tossPaymentButton.disabled = true;
    const errorElement = document.getElementById("toss-payment-error");

    try {
      const tossPayments = TossPayments(tossPaymentButton.dataset.clientKey);
      const payment = tossPayments.payment({
        customerKey: tossPaymentButton.dataset.customerKey
      });

      await payment.requestPayment({
        method: "CARD",
        amount: {
          currency: "KRW",
          value: Number(tossPaymentButton.dataset.amount)
        },
        orderId: tossPaymentButton.dataset.orderId,
        orderName: tossPaymentButton.dataset.orderName,
        successUrl: window.location.origin + tossPaymentButton.dataset.successUrl,
        failUrl: window.location.origin + tossPaymentButton.dataset.failUrl,
        customerName: tossPaymentButton.dataset.customerName,
        customerMobilePhone: tossPaymentButton.dataset.customerPhone,
        card: { flowMode: "DEFAULT" }
      });
    } catch (error) {
      errorElement.textContent = "결제창을 열지 못했습니다. 다시 시도해 주세요.";
      errorElement.hidden = false;
      tossPaymentButton.disabled = false;
    }
  });
}
