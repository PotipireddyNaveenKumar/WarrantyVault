document.addEventListener('DOMContentLoaded', function () {
  var menuButton = document.getElementById('menuButton');
  var navMenu = document.getElementById('navMenu');
  if (menuButton && navMenu) {
    menuButton.addEventListener('click', function () {
      var open = navMenu.classList.toggle('nav-open');
      menuButton.textContent = open ? 'Close menu' : 'Menu';
    });
  }

  // Generic unobtrusive confirmation dialog for forms with data-confirm
  document.querySelectorAll('form[data-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      var message = form.getAttribute('data-confirm') || 'Are you sure you want to proceed?';
      if (!confirm(message)) {
        e.preventDefault();
      }
    });
  });
});
