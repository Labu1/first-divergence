# first-divergence (İlk Ayrılık)

Yazılımın sanal çipte çalışıyor, gerçek kartta bozuluyor. İkisi tam olarak nerede
ayrılıyor?

`fdiv`, **aynı dosyayı** hem gerçek kartta hem [Renode](https://renode.io) içinde
çalıştırır, iki tarafta da çipin iç birimleriyle yapılan her okuma ve yazmayı
kaydeder ve ilk farkı kaynak kod satırıyla gösterir.

[English](README.md)

> **Durum: erken aşama.** Kayıt kodu, derleyici eklentisi, Renode tarafı ve
> karşılaştırma uçtan uca denendi. Kart tarafı yazıldı ve sahte bir bağlantı
> cihazıyla sınandı, ama **henüz gerçek kartta çalıştırılmadı.**

## Kurulum

Linux, Python 3.10+, LLVM başlıklarıyla birlikte Clang 18 ve Renode 1.17.1 gerekir.

```sh
sudo apt install clang-18 llvm-18 llvm-18-dev lld-18
export PATH=/usr/lib/llvm-18/bin:$PATH
git clone https://github.com/Labu1/first-divergence && cd first-divergence
make -C plugin
pip install '.[board]'
export RENODE=/renode/dosyasinin/yolu
```

## Sanal çipte dene

```sh
cd examples/f407-discovery
make
fdiv sim build/demo.elf --platform platforms/boards/stm32f4_discovery.repl \
     --setup codec.resc --offline -o sim.trace
fdiv show sim.trace --elf build/demo.elf
```

## Gerçek kartta dene

STM32F407G-DISC1 kartı yeterli, kablo bağlamak gerekmez: örnek, kartın üzerindeki ses
çipiyle konuşur. Kartı ST-LINK USB girişinden bağla ve şunları çalıştır:

```sh
pyocd pack install stm32f407vg
fdiv board build/demo.elf --target stm32f407vg --runs 3 -o board
fdiv compare --board board.*.trace --sim sim.trace --elf build/demo.elf \
     --rules known-differences.yaml
```

`fdiv board` karttaki yazılımın üzerine yazar. Şebeke elektriğine, motora veya büyük
bataryaya bağlı kart kullanma: kayıt kodu yazılımın zamanlamasını değiştirir.

## İki Renode sürümünü karşılaştır

Kart gerekmez. Aynı yazılımı iki Renode sürümünde çalıştırır, güncellemenin senin için
neyi değiştirdiğini gösterir:

```sh
fdiv versions build/demo.elf --old ~/renode_1.16.1/renode --new ~/renode_1.17.1/renode \
     --platform platforms/boards/stm32f4_discovery.repl --setup codec.resc --offline
```

*Neyin* değiştiğini söyler, hangi sürümün doğru olduğunu söylemez.

## Sınırlar

- Kayıt kodu yazılımı yavaşlatır. Tam zamanlamaya bağlı hatalar yer değiştirebilir.
  Gerçek karttaki yavaşlama henüz ölçülmedi.
- Otomatik kayıt yalnızca Clang ile çalışır. GCC desteği sıradaki büyük iş.
- Hazır derlenmiş kütüphaneler, elle yazılmış makine kodu, DMA ve SysTick gibi çekirdek
  birimleri görülmez.

Kendi projene ekleme: [docs/porting.md](docs/porting.md). Renode'da bulunan farklar:
[docs/findings.md](docs/findings.md) (ikisi de İngilizce).
