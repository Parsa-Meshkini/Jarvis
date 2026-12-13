// jsdom doesn't implement layout; components that scroll just need the method to exist.
Element.prototype.scrollIntoView = () => {}
