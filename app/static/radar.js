// Display the converted scores supplied by the prediction endpoint.
(() => {
  const canvas = document.getElementById('criteria-radar');
  if (!canvas) return;
  const axes = Array.from(document.querySelectorAll('[data-axis][data-score]'));
  if (axes.length < 3) return;
  const values = axes.map((axis) => Number(axis.dataset.score));
  if (values.some((value) => !Number.isFinite(value) || value < 1 || value > 5)) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const center = canvas.width / 2;
  const radius = canvas.width * .34;
  const point = (index, fraction) => {
    const angle = index * Math.PI * 2 / axes.length - Math.PI / 2;
    return [center + Math.cos(angle) * radius * fraction,
            center + Math.sin(angle) * radius * fraction];
  };
  function polygon(fractions) {
    ctx.beginPath();
    fractions.forEach((fraction, index) => {
      const [x, y] = point(index, fraction);
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.closePath();
  }
  ctx.lineWidth = 3;
  ctx.strokeStyle = '#d8e0d9';
  for (let level = 1; level <= 5; level += 1) {
    polygon(axes.map(() => level / 5));
    ctx.stroke();
  }
  ctx.font = '28px system-ui';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  axes.forEach((axis, index) => {
    const [x, y] = point(index, 1);
    ctx.beginPath(); ctx.moveTo(center, center); ctx.lineTo(x, y); ctx.stroke();
    const [labelX, labelY] = point(index, 1.2);
    ctx.fillStyle = '#19372e';
    ctx.fillText(axis.dataset.axis, labelX, labelY);
  });
  polygon(values.map((value) => value / 5));
  ctx.fillStyle = 'rgba(21, 93, 72, .18)';
  ctx.fill();
  ctx.strokeStyle = '#155d48';
  ctx.lineWidth = 5;
  ctx.stroke();
  values.forEach((value, index) => {
    const [x, y] = point(index, value / 5);
    ctx.beginPath(); ctx.arc(x, y, 7, 0, Math.PI * 2);
    ctx.fillStyle = '#155d48'; ctx.fill();
  });
})();
