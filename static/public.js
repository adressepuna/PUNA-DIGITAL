/* Le menu public est piloté exclusivement par navigation.js.
   Éviter un second gestionnaire de clic qui inversait deux fois son état. */
document.addEventListener("DOMContentLoaded", () => {
  const carousel = document.querySelector("[data-carousel]");
  if (carousel) {
    const slides = [...carousel.querySelectorAll(".carousel-slide")];
    const dots = [...carousel.querySelectorAll(".dot")];
    let current = 0;
    let timer;
    const show = index => {
      current = (index + slides.length) % slides.length;
      slides.forEach((slide, i) => slide.classList.toggle("active", i === current));
      dots.forEach((dot, i) => dot.classList.toggle("active", i === current));
    };
    const restart = () => {
      clearInterval(timer);
      timer = setInterval(() => show(current + 1), 6500);
    };
    carousel.querySelector("[data-prev]")?.addEventListener("click", () => { show(current - 1); restart(); });
    carousel.querySelector("[data-next]")?.addEventListener("click", () => { show(current + 1); restart(); });
    dots.forEach(dot => dot.addEventListener("click", () => { show(Number(dot.dataset.slide)); restart(); }));
    carousel.addEventListener("mouseenter", () => clearInterval(timer));
    carousel.addEventListener("mouseleave", restart);
    show(0);
    restart();
  }
});
