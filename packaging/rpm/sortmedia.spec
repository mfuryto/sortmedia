Name:           sortmedia
Version:        1.3.0
Release:        1%{?dist}
Summary:        Sort photos and videos using recording metadata
License:        MIT
URL:            https://github.com/mfuryto/sortmedia
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch
Requires:       python3 >= 3.10
Requires:       python3-pillow
Requires:       perl-Image-ExifTool

%description
Sortmedia reads recording dates from EXIF and video metadata and sorts media
into configurable directory structures.

%prep
%setup -q

%build

%install
install -d %{buildroot}%{_bindir} %{buildroot}%{_libdir}/sortmedia/bin
install -d %{buildroot}%{_libdir}/sortmedia/src/sortmedia
install -d %{buildroot}%{_mandir}/man1 %{buildroot}%{_docdir}/sortmedia
install -m 755 bin/sortmedia %{buildroot}%{_libdir}/sortmedia/bin/sortmedia
install -m 644 src/sortmedia/*.py %{buildroot}%{_libdir}/sortmedia/src/sortmedia/
ln -s ../%{_lib}/sortmedia/bin/sortmedia %{buildroot}%{_bindir}/sortmedia
install -m 644 man/sortmedia.1 %{buildroot}%{_mandir}/man1/sortmedia.1
install -m 644 README.md %{buildroot}%{_docdir}/sortmedia/

%files
%license LICENSE
%doc README.md CHANGELOG.md docs
%{_bindir}/sortmedia
%{_libdir}/sortmedia/
%{_mandir}/man1/sortmedia.1*

%changelog
* Thu Dec 17 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 1.3.0-1
- Add interactive history and selected undo; organize concise README and user manuals

* Thu Dec 17 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 1.2.0-1
- Harden Motion Photo export, verify device samples and manage temporary storage

* Thu Dec 17 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 1.1.0-1
- Add safe Motion Photo detection, video export and interactive management

* Wed Dec 16 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 1.0.0-1
- Prepare verified transfers, recoverable history, companion groups and concurrency protection

* Sun Nov 15 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 0.4.0-1
- Improve filename date parsing with explicit regional order and validated normalization

* Sun Nov 15 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 0.3.0-1
- Add predictable folder exclusions for sorting and maintenance

* Sat Aug 22 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 0.2.3-1
- Animate maintenance scans and recognize newer Live Photo metadata

* Sat Aug 22 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 0.2.2-1
- Add affected/total counts and phase-aware progress indicators

* Sat Aug 22 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 0.2.1-1
- Make maintenance tools config-free with recursive prompts

* Sat Aug 22 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 0.2.0-1
- Add safe recursive filename normalization for existing libraries

* Sat Aug 22 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 0.1.2-1
- Require metadata proof for Live Photo video cleanup

* Sat Aug 22 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 0.1.1-1
- Add Python 3.10 and Ubuntu 22.04 support

* Sat Aug 22 2026 Mikal Furyto <mfuryto@users.noreply.github.com> - 0.1.0-1
- Initial package
