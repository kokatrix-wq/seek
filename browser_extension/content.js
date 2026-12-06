(() => ({
  url: window.location.href,
  title: document.title.slice(0, 500),
  text: document.body.innerText.slice(0, 400000)
}))();

